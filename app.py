import os
import re
import html
import secrets
import hmac
import hashlib
import json
import smtplib
import sqlite3
import urllib.parse
import urllib.request
from email.message import EmailMessage
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import or_, and_, text, inspect as sa_inspect

from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, jsonify, send_from_directory
)
from werkzeug.security import generate_password_hash, check_password_hash
from flask_sqlalchemy import SQLAlchemy
from PIL import Image, ImageOps, UnidentifiedImageError
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

# ============================================================
# Константы и Конфигурация
# ============================================================
KRASNOYARSK_TZ = ZoneInfo("Asia/Krasnoyarsk")
SYSTEM_USER_ID = 0  # Нулевой ID зарезервирован только для системного аккаунта

def now_krasnoyarsk():
    return datetime.now(KRASNOYARSK_TZ).replace(tzinfo=None)

app = Flask(__name__)
limiter = Limiter(get_remote_address, app=app, default_limits=[], storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"))
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or os.urandom(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "1") == "1"

if not os.environ.get("SECRET_KEY"):
    app.logger.warning("SECRET_KEY is not configured; sessions will reset after restart.")

# Все изменяемые данные приложения хранятся в постоянной директории.
DATA_DIR = os.path.abspath(os.environ.get("DATA_DIR", "/app/data"))
os.makedirs(DATA_DIR, exist_ok=True)
app.config["DATA_DIR"] = DATA_DIR

# Пользовательские загрузки хранятся вне static и не исполняются веб-сервером.
UPLOAD_FOLDER = os.path.join(DATA_DIR, "uploads")
AVATAR_FOLDER = os.path.join(UPLOAD_FOLDER, "avatars")
MASTER_AVATAR_FOLDER = os.path.join(UPLOAD_FOLDER, "masters")
os.makedirs(AVATAR_FOLDER, exist_ok=True)
os.makedirs(MASTER_AVATAR_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 20_000_000

database_url = os.environ.get("DATABASE_URL")
db_path = os.path.join(DATA_DIR, "site.db")
legacy_db_path = os.path.join(app.instance_path, "site.db")

# Однократный безопасный перенос старой SQLite-базы.
# Существующую базу в /app/data никогда не перезаписываем.
if not database_url and not os.path.exists(db_path) and os.path.isfile(legacy_db_path):
    temporary_db_path = os.path.join(DATA_DIR, ".site.db.migrating")
    try:
        source = sqlite3.connect(legacy_db_path)
        destination = sqlite3.connect(temporary_db_path)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        os.replace(temporary_db_path, db_path)
        app.logger.info("Legacy database copied to persistent DATA_DIR.")
    except Exception:
        if os.path.exists(temporary_db_path):
            os.remove(temporary_db_path)
        raise

app.config["SQLALCHEMY_DATABASE_URI"] = database_url or f"sqlite:///{db_path}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

# ============================================================
# Модели БД
# ============================================================
class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(32), unique=True, nullable=False, index=True)
    lastname = db.Column(db.String(32), nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk)
    last_seen = db.Column(db.DateTime, default=now_krasnoyarsk)
    gender = db.Column(db.String(10), default="Мужской")
    
    role = db.Column(db.String(20), default="user", nullable=False)
    is_banned = db.Column(db.Boolean, default=False, nullable=False)
    mute_until = db.Column(db.DateTime, nullable=True)
    email = db.Column(db.String(254), unique=True, nullable=True, index=True)
    email_verified = db.Column(db.Boolean, nullable=False, default=False)
    yandex_id = db.Column(db.String(128), unique=True, nullable=True, index=True)

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)
    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)
    def is_muted(self):
        return self.mute_until and self.mute_until > now_krasnoyarsk()


class EmailCode(db.Model):
    __tablename__ = "email_codes"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    purpose = db.Column(db.String(32), nullable=False)
    code_hash = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    sent_at = db.Column(db.DateTime, nullable=False, default=now_krasnoyarsk)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    yandex_id = db.Column(db.String(128), nullable=True)

class Message(db.Model):
    __tablename__ = "messages"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    is_pinned = db.Column(db.Boolean, default=False)
    reply_to_id = db.Column(db.Integer, db.ForeignKey('messages.id'), nullable=True)
    is_edited = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk)

    user = db.relationship('User', backref=db.backref('messages', lazy=True))
    reply_to = db.relationship('Message', remote_side=[id], backref='replies')

class Dialog(db.Model):
    __tablename__ = "dialogs"
    id = db.Column(db.Integer, primary_key=True)
    user1_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    user2_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk)

class PrivateMessage(db.Model):
    __tablename__ = "private_messages"
    id = db.Column(db.Integer, primary_key=True)
    dialog_id = db.Column(db.Integer, db.ForeignKey('dialogs.id'), nullable=False)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    is_pinned = db.Column(db.Boolean, default=False)
    reply_to_id = db.Column(db.Integer, db.ForeignKey('private_messages.id'), nullable=True)
    is_edited = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk)
    is_read = db.Column(db.Boolean, default=False)

    sender = db.relationship('User', foreign_keys=[sender_id])
    reply_to = db.relationship('PrivateMessage', remote_side=[id], backref='replies')

class ActionLog(db.Model):
    __tablename__ = "action_logs"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    action = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk)
    user = db.relationship('User')

class HelpMessage(db.Model):
    __tablename__ = "help_messages"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    text = db.Column(db.Text, nullable=False)
    is_application = db.Column(db.Boolean, default=False)
    is_pinned = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(20), default="new")
    curator_id = db.Column(db.Integer, nullable=True)
    admin_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    channel = db.Column(db.String(20), default="admin")
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk)
    
    user = db.relationship('User', foreign_keys=[user_id])
    admin = db.relationship('User', foreign_keys=[admin_id])

class MasterCategory(db.Model):
    __tablename__ = "master_categories"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    position = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk, nullable=False)


class Master(db.Model):
    __tablename__ = "masters"
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    link = db.Column(db.String(500), nullable=True)
    phone = db.Column(db.String(40), nullable=True)
    avatar = db.Column(db.String(255), nullable=True)
    category_id = db.Column(db.Integer, db.ForeignKey('master_categories.id'), nullable=True)
    category = db.relationship('MasterCategory', backref='masters')
    created_at = db.Column(db.DateTime, default=now_krasnoyarsk, nullable=False)
    updated_at = db.Column(db.DateTime, default=now_krasnoyarsk, onupdate=now_krasnoyarsk, nullable=False)


# ============================================================
# МИГРАЦИЯ БАЗЫ И СОЗДАНИЕ СИСТЕМЫ
# ============================================================
with app.app_context():
    db.create_all()

    # Поля способов входа добавляются без удаления и перенумерации существующих пользователей.
    try: db.session.execute(text("ALTER TABLE users ADD COLUMN email VARCHAR(254)")); db.session.commit()
    except Exception: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE users ADD COLUMN email_verified BOOLEAN NOT NULL DEFAULT 0")); db.session.commit()
    except Exception: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE users ADD COLUMN yandex_id VARCHAR(128)")); db.session.commit()
    except Exception: db.session.rollback()
    try: db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users(email)")); db.session.commit()
    except Exception: db.session.rollback()
    try: db.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_yandex_id ON users(yandex_id)")); db.session.commit()
    except Exception: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE messages ADD COLUMN reply_to_id INTEGER")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE messages ADD COLUMN is_edited BOOLEAN DEFAULT 0")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE private_messages ADD COLUMN reply_to_id INTEGER")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE private_messages ADD COLUMN is_edited BOOLEAN DEFAULT 0")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE help_messages ADD COLUMN is_application BOOLEAN DEFAULT 0")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE help_messages ADD COLUMN is_pinned BOOLEAN DEFAULT 0")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE help_messages ADD COLUMN status VARCHAR(20) DEFAULT 'new'")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE help_messages ADD COLUMN curator_id INTEGER")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE help_messages ADD COLUMN admin_id INTEGER REFERENCES users(id)")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE help_messages ADD COLUMN channel VARCHAR(20) DEFAULT 'admin'")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE masters ADD COLUMN phone VARCHAR(40)")); db.session.commit()
    except: db.session.rollback()
    try: db.session.execute(text("ALTER TABLE masters ADD COLUMN category_id INTEGER REFERENCES master_categories(id)")); db.session.commit()
    except: db.session.rollback()

    default_master_categories = ["Мир Мастера", "Мир духа и тела", "Мир творчества", "Мир женщины", "Мир лошадок"]
    for category_position, category_name in enumerate(default_master_categories):
        category = MasterCategory.query.filter_by(name=category_name).first()
        if not category:
            category = MasterCategory(name=category_name, position=category_position)
            db.session.add(category)
        else:
            category.position = category_position
    db.session.commit()
    first_master_category = MasterCategory.query.order_by(MasterCategory.position.asc(), MasterCategory.id.asc()).first()
    if first_master_category:
        Master.query.filter(Master.category_id.is_(None)).update({Master.category_id: first_master_category.id}, synchronize_session=False)
        db.session.commit()

    # Безопасный перенос системных аккаунтов на ID 0.
    # Сначала создаём целевую запись, затем автоматически находим ВСЕ FK,
    # указывающие на users.id, переносим ссылки и только после этого удаляем старые записи.
    try:
        system_users = User.query.filter_by(role="system").order_by(User.id.asc()).all()
        target_system = db.session.get(User, SYSTEM_USER_ID)
        if target_system and target_system.role != "system":
            raise RuntimeError("Служебный ID 0 занят обычным пользователем; миграция остановлена.")

        if not system_users and not target_system:
            legacy_777 = db.session.get(User, 777)
            if legacy_777:
                legacy_777.role = "system"
                system_users = [legacy_777]

        legacy_system_users = [u for u in system_users if u.id != SYSTEM_USER_ID]
        if not target_system and (legacy_system_users or not system_users):
            system_username = "Система"
            if User.query.filter_by(username=system_username).first():
                system_username = "__system_account__"
            target_system = User(
                id=SYSTEM_USER_ID, username=system_username,
                lastname="Уведомления", role="system"
            )
            target_system.set_password(secrets.token_urlsafe(48))
            db.session.add(target_system)
            db.session.flush()

        if target_system:
            inspector = sa_inspect(db.engine)
            preparer = db.engine.dialect.identifier_preparer
            user_references = []
            for table_name in inspector.get_table_names():
                if table_name == "users":
                    continue
                for foreign_key in inspector.get_foreign_keys(table_name):
                    if foreign_key.get("referred_table") != "users":
                        continue
                    local_columns = foreign_key.get("constrained_columns") or []
                    remote_columns = foreign_key.get("referred_columns") or []
                    user_references.extend(
                        (table_name, local_column)
                        for local_column, remote_column in zip(local_columns, remote_columns)
                        if remote_column == "id"
                    )

            for legacy_user in legacy_system_users:
                old_id = legacy_user.id
                for table_name, column_name in user_references:
                    table_sql = preparer.quote(table_name)
                    column_sql = preparer.quote(column_name)
                    db.session.execute(text(
                        f"UPDATE {table_sql} SET {column_sql} = :new_id WHERE {column_sql} = :old_id"
                    ), {"new_id": SYSTEM_USER_ID, "old_id": old_id})
                db.session.delete(legacy_user)
            db.session.commit()
            db.session.expire_all()
            if legacy_system_users:
                app.logger.info(
                    "Системные аккаунты перенесены на ID %s; старых записей: %s",
                    SYSTEM_USER_ID, len(legacy_system_users)
                )
        else:
            db.session.commit()
            app.logger.info("Системный аккаунт уже находится на зарезервированном ID.")

    except Exception:
        db.session.rollback()
        app.logger.exception("Безопасная миграция системного аккаунта не выполнена; транзакция отменена.")
        raise

    # PostgreSQL: корректируем sequence только если для users.id она действительно существует.
    if db.engine.dialect.name == "postgresql":
        sequence_name = db.session.execute(
            text("SELECT pg_get_serial_sequence('users', 'id')")
        ).scalar()
        if sequence_name:
            db.session.execute(text("""
                SELECT setval(
                    :sequence_name,
                    COALESCE((SELECT MAX(id) FROM users WHERE id > 0), 1),
                    EXISTS(SELECT 1 FROM users WHERE id > 0)
                )
            """), {"sequence_name": sequence_name})
            db.session.commit()

# ============================================================
# Хелперы
# ============================================================
USERNAME_RE = re.compile(r"^[а-яА-ЯёЁ0-9_]{3,32}$")
STAFF_ROLES = {"owner", "co_owner", "admin", "moderator"}
PASSWORD_RE = re.compile(r"^[a-zA-Zа-яА-ЯёЁ0-9]{12,64}$")


EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
OTP_PURPOSE_EMAIL = "email_verify"
OTP_PURPOSE_YANDEX = "yandex_link"

def normalize_email(value):
    return (value or "").strip().lower()

def email_configured():
    return bool(os.environ.get("SMTP_HOST") and os.environ.get("SMTP_FROM"))

def send_security_email(recipient, subject, body):
    host = os.environ.get("SMTP_HOST")
    sender = os.environ.get("SMTP_FROM")
    if not host or not sender:
        raise RuntimeError("Почтовый сервер не настроен: задайте SMTP_HOST и SMTP_FROM в Bothost.")
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = recipient
    message.set_content(body)
    port = int(os.environ.get("SMTP_PORT", "587"))
    timeout = 15
    if os.environ.get("SMTP_USE_SSL", "0") == "1":
        with smtplib.SMTP_SSL(host, port, timeout=timeout) as smtp:
            if os.environ.get("SMTP_USERNAME"):
                smtp.login(os.environ["SMTP_USERNAME"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as smtp:
            smtp.ehlo()
            if os.environ.get("SMTP_USE_TLS", "1") == "1":
                smtp.starttls()
                smtp.ehlo()
            if os.environ.get("SMTP_USERNAME"):
                smtp.login(os.environ["SMTP_USERNAME"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(message)

def otp_digest(code, user_id, purpose):
    secret = app.config["SECRET_KEY"]
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    return hmac.new(secret, f"{user_id}:{purpose}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()

def issue_email_code(user, purpose=OTP_PURPOSE_EMAIL, yandex_id=None, force=False):
    now = now_krasnoyarsk()
    record = EmailCode.query.filter_by(user_id=user.id, purpose=purpose).first()
    if record and not force and now - record.sent_at < timedelta(seconds=60):
        return False, "Повторно отправить код можно через минуту."
    code = f"{secrets.randbelow(100000000):08d}"
    if not record:
        record = EmailCode(user_id=user.id, purpose=purpose)
        db.session.add(record)
    record.code_hash = otp_digest(code, user.id, purpose)
    record.expires_at = now + timedelta(minutes=10)
    record.sent_at = now
    record.attempts = 0
    record.yandex_id = yandex_id
    db.session.commit()
    subject = "Код подтверждения Amina-bot"
    body = (f"Ваш код: {code}\n\nКод действует 10 минут.\n"
            "Не сообщайте его другим людям. Если вы не запрашивали код, просто проигнорируйте письмо.")
    try:
        send_security_email(user.email, subject, body)
    except Exception:
        db.session.delete(record)
        db.session.commit()
        app.logger.exception("Не удалось отправить код подтверждения")
        raise
    return True, "Код отправлен на вашу почту."

def verify_email_code(user, purpose, code):
    record = EmailCode.query.filter_by(user_id=user.id, purpose=purpose).first()
    if not record:
        return False, "Запросите новый код."
    now = now_krasnoyarsk()
    if record.expires_at <= now:
        db.session.delete(record)
        db.session.commit()
        return False, "Срок действия кода истёк. Запросите новый."
    if record.attempts >= 5:
        db.session.delete(record)
        db.session.commit()
        return False, "Превышено число попыток. Запросите новый код."
    if not re.fullmatch(r"[0-9]{8}", code or "") or not hmac.compare_digest(record.code_hash, otp_digest(code, user.id, purpose)):
        record.attempts += 1
        if record.attempts >= 5:
            db.session.delete(record)
            db.session.commit()
            return False, "Превышено число попыток. Запросите новый код."
        db.session.commit()
        return False, "Неверный код."
    db.session.delete(record)
    db.session.commit()
    return True, "Код подтверждён."

def otp_resend_seconds(user, purpose):
    record = EmailCode.query.filter_by(user_id=user.id, purpose=purpose).first()
    if not record:
        return 0
    remaining = 60 - int((now_krasnoyarsk() - record.sent_at).total_seconds())
    return max(0, remaining)


def yandex_configured():
    return bool(os.environ.get("YANDEX_CLIENT_ID") and os.environ.get("YANDEX_CLIENT_SECRET"))

def yandex_redirect_uri():
    return os.environ.get("YANDEX_REDIRECT_URI") or url_for("yandex_callback", _external=True, _scheme="https")

def yandex_request(url, data=None, token=None):
    headers = {"Accept": "application/json", "User-Agent": "Amina-bot"}
    if token:
        headers["Authorization"] = "OAuth " + token
    payload = urllib.parse.urlencode(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST" if payload else "GET")
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))

def unique_yandex_username(yandex_id):
    suffix = re.sub(r"\D", "", str(yandex_id))[-8:] or secrets.token_hex(4)
    candidate = "Яндекс" + suffix
    while User.query.filter_by(username=candidate).first():
        candidate = "Яндекс" + secrets.token_hex(4)
    return candidate

def validate_registration(username, password, password2):
    errors = []
    if not USERNAME_RE.match(username or ""): errors.append("Логин: 3–32 символа, только русские буквы, цифры и _")
    if not password: errors.append("Пароль обязателен")
    elif len(password) < 12: errors.append("Пароль должен быть не короче 12 символов")
    elif not PASSWORD_RE.match(password): errors.append("Пароль: только буквы (рус/лат) и цифры")
    if password != password2: errors.append("Пароли не совпадают")
    return errors

def clean_text(text):
    if not text: return ""
    return html.escape(text.strip())

@app.before_request
def update_last_seen():
    uid = session.get("user_id")
    if uid:
        user = db.session.get(User, uid)
        now = now_krasnoyarsk()
        # Не записываем last_seen при каждом AJAX-опросе чата.
        if user and (not user.last_seen or now - user.last_seen >= timedelta(minutes=1)):
            user.last_seen = now
            db.session.commit()
@app.before_request
def protect_state_changes():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        expected = session.get("_csrf_token", "")
        supplied = request.headers.get("X-CSRFToken") or request.form.get("_csrf_token", "")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            return jsonify({"error": "CSRF token missing or invalid"}), 400


@app.after_request
def add_security_headers(response):
    # Defense in depth. Inline handlers are retained for the existing UI, but eval is not needed.
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self'; img-src 'self' https: data: blob:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "script-src 'self' 'unsafe-inline'; connect-src 'self'"
    )
    return response

@app.context_processor
def inject_csrf_token():
    return {"csrf_token": session.get("_csrf_token", "")}

def get_current_user():
    uid = session.get("user_id")
    if not uid: return None
    user = db.session.get(User, uid)
    if user and user.is_banned:
        session.clear()
        return None
    return user

def can_manage(actor, target, action):
    if not actor or not target or actor.id == target.id: return False
    if actor.role == "owner": return target.role != "system" 
    if actor.role == "co_owner":
        if target.role in ["owner", "co_owner", "system"]: return False
        return True
    if actor.role == "admin":
        if target.role in ["owner", "co_owner", "admin", "system"]: return False
        return True
    if actor.role == "moderator":
        if target.role != "user": return False
        if action in ["mute", "unmute", "pin"]: return True
        return False
    return False

def get_or_create_dialog(u1_id, u2_id):
    d = Dialog.query.filter(or_(and_(Dialog.user1_id == u1_id, Dialog.user2_id == u2_id), and_(Dialog.user1_id == u2_id, Dialog.user2_id == u1_id))).first()
    if not d:
        d = Dialog(user1_id=u1_id, user2_id=u2_id)
        db.session.add(d)
        db.session.commit()
    return d

def get_user_dialog(dialog_id, user):
    if not user:
        return None
    dialog = db.session.get(Dialog, dialog_id)
    if not dialog or user.id not in (dialog.user1_id, dialog.user2_id):
        return None
    return dialog

def log_action(action_text):
    user = get_current_user()
    if user:
        db.session.add(ActionLog(user_id=user.id, action=action_text))
        db.session.commit()

# ============================================================
# Роуты: Авторизация и Профиль
# ============================================================
@app.route("/")
def index():
    return redirect(url_for("profile") if "user_id" in session else url_for("login"))

@app.route("/register", methods=["GET", "POST"])
@limiter.limit("3 per hour", methods=["POST"])
def register():
    needs_owner_bootstrap = User.query.filter(User.role != "system").count() == 0
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        lastname = request.form.get("lastname", "").strip()
        email = normalize_email(request.form.get("email"))
        password = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        errors = validate_registration(username, password, password2)
        if not EMAIL_RE.fullmatch(email) or len(email) > 254:
            errors.append("Укажи корректный адрес электронной почты.")
        if len(lastname) > 32:
            errors.append("Фамилия: не более 32 символов")
        if needs_owner_bootstrap:
            bootstrap_token = os.environ.get("OWNER_BOOTSTRAP_TOKEN", "")
            supplied_token = request.form.get("owner_token", "")
            if not bootstrap_token or not supplied_token or not hmac.compare_digest(bootstrap_token, supplied_token):
                errors.append("Первичная регистрация закрыта: настройте OWNER_BOOTSTRAP_TOKEN в переменных окружения Bothost.")
        if User.query.filter_by(username=username).first():
            errors.append("Такой логин уже занят")
        if User.query.filter_by(email=email).first():
            errors.append("Этот адрес электронной почты уже зарегистрирован.")
        if not email_configured():
            errors.append("Отправка писем ещё не настроена. Обратитесь к владельцу сайта.")
        if errors:
            for error in errors: flash(error, "error")
            return render_template("register.html", username=username, lastname=lastname, email=email, needs_owner_bootstrap=needs_owner_bootstrap)
        user = User(username=username, lastname=lastname, email=email, email_verified=False,
                    role="owner" if needs_owner_bootstrap else "user")
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        try:
            issue_email_code(user)
        except Exception:
            db.session.delete(user)
            db.session.commit()
            flash("Не удалось отправить письмо. Проверьте адрес или попробуйте позже.", "error")
            return render_template("register.html", username=username, lastname=lastname, email=email, needs_owner_bootstrap=needs_owner_bootstrap)
        session.clear()
        session["pending_email_user_id"] = user.id
        flash("Мы отправили 8-значный код на вашу почту.", "success")
        return redirect(url_for("verify_email"))
    return render_template("register.html", needs_owner_bootstrap=needs_owner_bootstrap)

@app.route("/verify-email", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def verify_email():
    user_id = session.get("pending_email_user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user or user.email_verified:
        session.pop("pending_email_user_id", None)
        return redirect(url_for("login"))
    if request.method == "POST":
        action = request.form.get("action", "verify")
        if action == "resend":
            try:
                ok, message = issue_email_code(user)
                flash(message, "success" if ok else "error")
            except Exception:
                flash("Не удалось отправить письмо. Попробуйте позже.", "error")
        else:
            ok, message = verify_email_code(user, OTP_PURPOSE_EMAIL, request.form.get("code", ""))
            if ok:
                user.email_verified = True
                db.session.commit()
                session.clear()
                session["user_id"] = user.id
                if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    return jsonify({"ok": True, "message": "Почта подтверждена.", "redirect": url_for("profile")})
                flash("Почта подтверждена. Добро пожаловать!", "success")
                return redirect(url_for("profile"))
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": message}), 400
            flash(message, "error")
    return render_template("verify_code.html", email=user.email, purpose="email", resend_seconds=otp_resend_seconds(user, OTP_PURPOSE_EMAIL))

@app.route("/account/email", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def add_account_email():
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))
    if request.method == "POST":
        email = normalize_email(request.form.get("email"))
        if not EMAIL_RE.fullmatch(email) or len(email) > 254:
            flash("Укажи корректный адрес электронной почты.", "error")
        elif User.query.filter(User.email == email, User.id != user.id).first():
            flash("Этот адрес уже используется другим аккаунтом.", "error")
        elif not email_configured():
            flash("Отправка писем ещё не настроена владельцем сайта.", "error")
        else:
            old_email, old_verified = user.email, user.email_verified
            user.email, user.email_verified = email, False
            db.session.commit()
            try:
                issue_email_code(user, force=True)
                session["pending_email_user_id"] = user.id
                flash("Отправили код на новую почту. Подтвердите её.", "success")
                return redirect(url_for("verify_email"))
            except Exception:
                user.email, user.email_verified = old_email, old_verified
                db.session.commit()
                flash("Не удалось отправить письмо. Проверьте настройки почты или попробуйте позже.", "error")
    return render_template("add_email.html", email=user.email or "")

@app.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login():
    if request.method == "POST":
        email = normalize_email(request.form.get("email"))
        legacy_username = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter(db.func.lower(User.email) == email).first()
        if not user and legacy_username:
            # Временная совместимость для старых аккаунтов без email.
            user = User.query.filter_by(username=legacy_username, email=None).first()
        if user and user.check_password(password):
            if user.is_banned:
                flash("Ваш аккаунт заблокирован администрацией.", "error")
                return render_template("login.html")
            if user.role == "system":
                flash("Вход в системный аккаунт запрещен.", "error")
                return render_template("login.html")
            if not user.email:
                flash("Для старого аккаунта добавьте и подтвердите почту в профиле.", "error")
            elif not user.email_verified:
                session["pending_email_user_id"] = user.id
                flash("Сначала подтвердите адрес электронной почты.", "error")
                return redirect(url_for("verify_email"))
            session.clear()
            session["user_id"] = user.id
            return redirect(url_for("profile"))
        flash("Неверная почта или пароль", "error")
    return render_template("login.html")

@app.route("/password-reset", methods=["GET", "POST"])
@limiter.limit("3 per hour", methods=["POST"])
def password_reset():
    if request.method == "POST":
        email = normalize_email(request.form.get("email"))
        user = User.query.filter(db.func.lower(User.email) == email, User.email_verified == True).first()
        if user and email_configured():
            try:
                issue_email_code(user, "password_reset", force=True)
                session["pending_password_reset_user_id"] = user.id
                flash("Если адрес зарегистрирован, код отправлен на почту.", "success")
                return redirect(url_for("password_reset_confirm"))
            except Exception:
                app.logger.exception("Password reset email failed")
        flash("Если адрес зарегистрирован и подтверждён, мы отправили код. Проверьте почту.", "success")
    return render_template("password_reset.html")

@app.route("/password-reset/confirm", methods=["GET", "POST"])
@limiter.limit("5 per 10 minutes", methods=["POST"])
def password_reset_confirm():
    user_id = session.get("pending_password_reset_user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user or not user.email_verified:
        session.pop("pending_password_reset_user_id", None)
        return redirect(url_for("password_reset"))
    if request.method == "POST":
        if request.form.get("action") == "resend":
            try:
                ok, message = issue_email_code(user, "password_reset")
                flash(message, "success" if ok else "error")
            except Exception:
                flash("Не удалось отправить новый код.", "error")
            return render_template("verify_code.html", email=user.email, purpose="reset", resend_seconds=otp_resend_seconds(user, "password_reset"))
        password = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        if len(password) < 12 or not PASSWORD_RE.fullmatch(password):
            message = "Пароль должен содержать 12–64 символа: только буквы и цифры."
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": message}), 400
            flash(message, "error")
        elif password != password2:
            message = "Пароли не совпадают."
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": message}), 400
            flash(message, "error")
        else:
            ok, message = verify_email_code(user, "password_reset", request.form.get("code", ""))
            if ok:
                user.set_password(password)
                db.session.commit()
                session.clear()
                if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    return jsonify({"ok": True, "message": "Пароль изменён.", "redirect": url_for("login")})
                flash("Пароль изменён. Теперь войдите с новым паролем.", "success")
                return redirect(url_for("login"))
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": message}), 400
            flash(message, "error")
    return render_template("verify_code.html", email=user.email, purpose="reset", resend_seconds=otp_resend_seconds(user, "password_reset"))

@app.route("/auth/yandex")
@limiter.limit("10 per minute")
def yandex_login():
    if not yandex_configured():
        flash("Вход через Яндекс ID пока не настроен владельцем сайта.", "error")
        return redirect(url_for("login"))
    state = secrets.token_urlsafe(32)
    session["yandex_oauth_state"] = state
    session["yandex_link_user_id"] = session.get("user_id")
    params = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": os.environ["YANDEX_CLIENT_ID"],
        "redirect_uri": yandex_redirect_uri(),
        "state": state,
        "scope": "login:info login:email"
    })
    return redirect("https://oauth.yandex.ru/authorize?" + params)

@app.route("/auth/yandex/callback")
@limiter.limit("10 per minute")
def yandex_callback():
    expected_state = session.pop("yandex_oauth_state", None)
    returned_state = request.args.get("state")
    code = request.args.get("code")
    if not expected_state or not returned_state or not hmac.compare_digest(expected_state, returned_state) or not code:
        flash("Не удалось подтвердить авторизацию Яндекса. Попробуйте снова.", "error")
        return redirect(url_for("login"))
    try:
        token_data = yandex_request("https://oauth.yandex.ru/token", {
            "grant_type": "authorization_code", "code": code,
            "client_id": os.environ["YANDEX_CLIENT_ID"],
            "client_secret": os.environ["YANDEX_CLIENT_SECRET"],
            "redirect_uri": yandex_redirect_uri()
        })
        token = token_data.get("access_token")
        if not token:
            raise RuntimeError("Yandex did not return access token")
        profile = yandex_request("https://login.yandex.ru/info?format=json", token=token)
        yandex_id = str(profile.get("id") or "")
        if not yandex_id:
            raise RuntimeError("Yandex profile has no ID")
    except Exception:
        app.logger.exception("Yandex OAuth failed")
        flash("Яндекс не подтвердил вход. Попробуйте ещё раз.", "error")
        return redirect(url_for("login"))

    link_user_id = session.pop("yandex_link_user_id", None)
    if link_user_id:
        current = db.session.get(User, link_user_id)
        if not current or session.get("user_id") != current.id or not current.email_verified:
            flash("Для привязки сначала войдите в подтверждённый аккаунт по почте.", "error")
            return redirect(url_for("login"))
        existing = User.query.filter_by(yandex_id=yandex_id).first()
        if existing and existing.id != current.id:
            flash("Этот Яндекс ID уже привязан к другому аккаунту.", "error")
            return redirect(url_for("profile"))
        try:
            ok, message = issue_email_code(current, OTP_PURPOSE_YANDEX, yandex_id=yandex_id)
        except Exception:
            flash("Не удалось отправить код для подтверждения привязки.", "error")
            return redirect(url_for("profile"))
        session["pending_yandex_link_user_id"] = current.id
        session["pending_yandex_link_id"] = yandex_id
        flash(message + " Введите его, чтобы завершить привязку Яндекс ID.", "success")
        return redirect(url_for("verify_yandex_link"))

    user = User.query.filter_by(yandex_id=yandex_id).first()
    if not user:
        yandex_email = normalize_email(profile.get("default_email") or "")
        if yandex_email and not EMAIL_RE.fullmatch(yandex_email):
            yandex_email = ""
        if yandex_email:
            user = User.query.filter_by(email=yandex_email).first()
            if user:
                flash("Этот адрес уже используется. Войдите по почте и привяжите Яндекс ID из своего аккаунта.", "error")
                return redirect(url_for("login"))
        username = unique_yandex_username(yandex_id)
        display_name = (profile.get("display_name") or "").strip()
        parts = display_name.split(" ", 1)
        user = User(username=username, lastname=(parts[1][:32] if len(parts) > 1 else None),
                    email=yandex_email or None, email_verified=bool(yandex_email), yandex_id=yandex_id, role="user")
        user.set_password(secrets.token_urlsafe(48))
        db.session.add(user)
        db.session.commit()
    if user.is_banned:
        flash("Ваш аккаунт заблокирован администрацией.", "error")
        return redirect(url_for("login"))
    session.clear()
    session["user_id"] = user.id
    return redirect(url_for("profile"))

@app.route("/auth/yandex/link/verify", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def verify_yandex_link():
    user_id = session.get("pending_yandex_link_user_id")
    user = db.session.get(User, user_id) if user_id else None
    if not user or session.get("user_id") != user.id:
        session.pop("pending_yandex_link_user_id", None)
        return redirect(url_for("login"))
    if request.method == "POST":
        if request.form.get("action") == "resend":
            try:
                ok, message = issue_email_code(user, OTP_PURPOSE_YANDEX,
                    yandex_id=session.get("pending_yandex_link_id"))
                flash(message, "success" if ok else "error")
            except Exception:
                flash("Не удалось отправить новый код.", "error")
        else:
            ok, message = verify_email_code(user, OTP_PURPOSE_YANDEX, request.form.get("code", ""))
            if ok and session.get("pending_yandex_link_id"):
                user.yandex_id = session["pending_yandex_link_id"]
                db.session.commit()
                session.pop("pending_yandex_link_user_id", None)
                session.pop("pending_yandex_link_id", None)
                if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    return jsonify({"ok": True, "message": "Яндекс ID привязан.", "redirect": url_for("profile")})
                flash("Яндекс ID успешно привязан к вашему аккаунту.", "success")
                return redirect(url_for("profile"))
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"ok": False, "message": message}), 400
            flash(message, "error")
    return render_template("verify_code.html", email=user.email, purpose="yandex", resend_seconds=otp_resend_seconds(user, OTP_PURPOSE_YANDEX))

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/avatars/<int:user_id>")
def avatar_image(user_id):
    # Отдаём только заранее перекодированный WebP с фиксированным именем.
    filename = f"{user_id}.webp"
    if not os.path.isfile(os.path.join(AVATAR_FOLDER, filename)):
        return "", 404
    response = send_from_directory(AVATAR_FOLDER, filename, mimetype="image/webp", max_age=0)
    response.headers["Cache-Control"] = "no-cache, must-revalidate"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response

@app.route("/profile/avatar", methods=["POST"])
def upload_avatar():
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))
    if user.is_banned:
        session.clear()
        return redirect(url_for("login"))

    uploaded = request.files.get("avatar")
    if not uploaded or not uploaded.filename:
        flash("Выбери изображение для аватарки.", "error")
        return redirect(url_for("profile"))

    try:
        raw = uploaded.stream.read(3 * 1024 * 1024 + 1)
        if not raw or len(raw) > 3 * 1024 * 1024:
            raise ValueError("Размер файла должен быть не больше 3 МБ.")

        from io import BytesIO
        with Image.open(BytesIO(raw)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("Поддерживаются только JPG, PNG и WebP.")
            source.verify()

        with Image.open(BytesIO(raw)) as source:
            if source.width < 32 or source.height < 32 or source.width * source.height > 20_000_000:
                raise ValueError("Недопустимые размеры изображения.")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image = ImageOps.fit(image, (256, 256), method=Image.Resampling.LANCZOS)
            temporary_path = os.path.join(AVATAR_FOLDER, f".{user.id}.{secrets.token_hex(8)}.tmp")
            final_path = os.path.join(AVATAR_FOLDER, f"{user.id}.webp")
            image.save(temporary_path, format="WEBP", quality=78, method=5)
            os.replace(temporary_path, final_path)

        flash("Аватарка обновлена.", "success")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError) as error:
        flash(str(error) if isinstance(error, ValueError) else "Не удалось прочитать изображение. Выбери обычный JPG, PNG или WebP.", "error")

    return redirect(url_for("profile"))

@app.route("/profile", methods=["GET", "POST"])
def profile():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    if user.is_banned: session.clear(); return redirect(url_for("login"))
    
    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_info":
            user.lastname = clean_text(request.form.get("lastname", ""))
            user.gender = request.form.get("gender", "Мужской")
            db.session.commit()
            flash("Профиль обновлён", "success")
        elif action == "change_password":
            old_pass = request.form.get("old_password", "")
            new_pass = request.form.get("new_password", "")
            new_pass2 = request.form.get("new_password2", "")
            
            if not user.check_password(old_pass): flash("Неверный старый пароль", "error")
            elif new_pass != new_pass2: flash("Новые пароли не совпадают", "error")
            elif len(new_pass) < 12 or not PASSWORD_RE.match(new_pass): flash("Новый пароль должен быть от 12 символов", "error")
            else:
                user.set_password(new_pass)
                db.session.commit()
                flash("Пароль успешно изменён!", "success")
        return redirect(url_for("profile"))
    avatar_exists = os.path.isfile(os.path.join(AVATAR_FOLDER, f"{user.id}.webp"))
    return render_template("profile.html", user=user, avatar_exists=avatar_exists)

@app.route("/user/<int:user_id>")
def user_profile(user_id):
    actor = get_current_user()
    if not actor: return redirect(url_for("login"))
    target = db.session.get(User, user_id)
    if not target: return "Пользователь не найден", 404

    perms = {
        "mute": can_manage(actor, target, "mute"),
        "ban": can_manage(actor, target, "ban"),
        "admin": actor.role == "owner" and target.role not in ["owner", "system"],
        "moderator": (actor.role in ["owner", "co_owner", "admin"]) and target.role in ["user", "moderator"],
        "co_owner": actor.role == "owner" and target.role not in ["owner", "system"]
    }
    avatar_exists = os.path.isfile(os.path.join(AVATAR_FOLDER, f"{target.id}.webp"))
    return render_template("user_profile.html", target=target, perms=perms, now=now_krasnoyarsk(), avatar_exists=avatar_exists)

@app.route("/user/<int:user_id>/action", methods=["POST"])
def user_action(user_id):
    actor = get_current_user()
    target = db.session.get(User, user_id)
    if not actor or not target: return redirect(url_for("profile"))
    action = request.form.get("action")
    
    if action in ["mute", "unmute"] and can_manage(actor, target, action):
        if action == "mute":
            mins = int(request.form.get("minutes", 10))
            target.mute_until = now_krasnoyarsk() + timedelta(minutes=max(10, min(mins, 4320)))
            log_action(f"Замутил {target.username} на {mins} мин.")
            flash(f"Пользователь замучен на {mins} мин.", "success")
        else:
            target.mute_until = None
            log_action(f"Снял мут с {target.username}")
            flash("Мут снят.", "success")
    elif action in ["ban", "unban"] and can_manage(actor, target, "ban"):
        target.is_banned = (action == "ban")
        log_action(f"Забанил {target.username}" if action == "ban" else f"Разбанил {target.username}")
        flash("Пользователь забанен." if action == "ban" else "Пользователь разбанен.", "success")
    elif action in ["set_mod", "unset_mod"] and can_manage(actor, target, "moderator"):
        target.role = "moderator" if action == "set_mod" else "user"
        log_action(f"Выдал модерку {target.username}" if action == "set_mod" else f"Снял модерку с {target.username}")
        flash("Права модератора изменены.", "success")
    elif action in ["set_admin", "unset_admin"] and can_manage(actor, target, "admin"):
        target.role = "admin" if action == "set_admin" else "user"
        log_action(f"Выдал админку {target.username}" if action == "set_admin" else f"Снял админку с {target.username}")
        flash("Права администратора изменены.", "success")
    elif action == "set_co_owner" and actor.role == "owner" and target.role not in ["owner", "system"]:
        target.role = "co_owner"
        log_action(f"Выдал со-владельца {target.username}")
        flash("Права со-владельца выданы.", "success")
    elif action == "unset_co_owner" and actor.role == "owner" and target.role == "co_owner":
        target.role = "user"
        log_action(f"Снял со-владельца с {target.username}")
        flash("Права со-владельца сняты.", "success")

    db.session.commit()
    return redirect(url_for("user_profile", user_id=user_id))

# ============================================================
# Роуты: Поддержка, Мастера, Админы, Чат помощи
# ============================================================
@app.route("/support")
def support():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    
    # Ищем диалог с системой для карточки уведомлений
    sys_dialog = Dialog.query.filter(or_(
        and_(Dialog.user1_id == user.id, Dialog.user2_id == SYSTEM_USER_ID),
        and_(Dialog.user1_id == SYSTEM_USER_ID, Dialog.user2_id == user.id)
    )).first()
    
    return render_template("support.html", sys_dialog=sys_dialog)

@app.route("/volunteer_apply", methods=["POST"])
def volunteer_apply():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    
    name = clean_text(request.form.get("name", ""))
    age = clean_text(request.form.get("age", ""))
    # Получаем список выбранных сфер (чекбоксы)
    spheres_list = request.form.getlist("sphere")
    spheres_list = [clean_text(s) for s in spheres_list if s.strip()]
    sphere_text = ", ".join(spheres_list)
    
    info = clean_text(request.form.get("info", ""))
    
    if not name or not age or not spheres_list:
        flash("Заполните обязательные поля анкеты (Имя, Возраст, Сфера)", "error")
        return redirect(url_for("support"))
        
    if len(spheres_list) > 2:
        flash("Можно выбрать не более 2 сфер.", "error")
        return redirect(url_for("support"))
    
    text_body = f"📝 ЗАЯВКА НА ВОЛОНТЁРСТВО\n\nОт кого: {user.username} (ID: {user.id})\nИмя: {name}\nВозраст: {age}\nСфера: {sphere_text}\nДоп. инфо: {info}"
    
    msg = HelpMessage(user_id=user.id, text=text_body, is_application=True, status="new", channel="admin")
    db.session.add(msg)
    db.session.commit()
    
    flash("Спасибо! Ваша заявка отправлена в Чат администрации.", "success")
    return redirect(url_for("support"))

@app.route("/application/<int:msg_id>/action", methods=["POST"])
def application_action(msg_id):
    admin = get_current_user()
    if not admin or admin.role not in ["owner", "co_owner", "admin", "moderator"]:
        return jsonify({"error": "denied"}), 403
        
    app_msg = db.session.get(HelpMessage, msg_id)
    if not app_msg or not app_msg.is_application: return jsonify({"error": "not found"}), 404
    
    action = (request.get_json(silent=True) or {}).get("action")
    applicant = db.session.get(User, app_msg.user_id)
    sys_user = db.session.get(User, SYSTEM_USER_ID)
    
    if action == "approve":
        app_msg.status = "approved"
        app_msg.curator_id = 7
        app_msg.admin_id = admin.id
        db.session.commit()
        
        d = get_or_create_dialog(applicant.id, sys_user.id)
        text_pm = f"🎉 <b>Ваша заявка на волонтёрство одобрена!</b>\n\nПожалуйста, свяжитесь с организатором: <a href='/chats/start/7' style='color:#2563eb; font-weight:bold;'>Организатор</a>"
        db.session.add(PrivateMessage(dialog_id=d.id, sender_id=sys_user.id, text=text_pm))
        
        db.session.commit()
        return jsonify({"ok": True})
        
    elif action == "reject":
        app_msg.status = "rejected"
        app_msg.admin_id = admin.id
        db.session.commit()
        
        d = get_or_create_dialog(applicant.id, sys_user.id)
        text_pm = "😔 К сожалению, ваша заявка на волонтёрство была отклонена. Спасибо за отклик!"
        db.session.add(PrivateMessage(dialog_id=d.id, sender_id=sys_user.id, text=text_pm))
        
        db.session.commit()
        return jsonify({"ok": True})
        
    return jsonify({"error": "invalid"}), 400

@app.route("/masters")
def masters():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    return render_template("masters.html", is_master_admin=(user.role == "owner"))

@app.route("/help_chat")
def help_chat():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    if user.role not in STAFF_ROLES: return redirect(url_for("profile"))
    return render_template("help_chat.html", user=user)

@app.route("/help_chat/messages")
def help_chat_messages():
    user = get_current_user()
    if not user: return jsonify({"error": "auth"}), 401
    if user.role not in STAFF_ROLES: return jsonify({"error": "denied"}), 403
    msgs = HelpMessage.query.filter(
        HelpMessage.channel == "admin",
        HelpMessage.id > request.args.get("since", 0, type=int)
    ).order_by(HelpMessage.id.asc()).all()
    result = []
    for m in msgs:
        result.append({
            "id": m.id, "username": html.escape(m.user.username or "", quote=True), "lastname": html.escape(m.user.lastname or "", quote=True), "user_id": m.user.id,
            "role": m.user.role, "text": m.text, "time": m.created_at.strftime("%H:%M"),
            "is_application": m.is_application,
            "status": m.status,
            "admin_name": m.admin.username if m.admin else None
        })
    return jsonify(result)

@app.route("/help_chat/send", methods=["POST"])
def help_chat_send():
    user = get_current_user()
    if not user or user.role not in ["owner", "co_owner", "admin", "moderator"]:
        return jsonify({"error": "denied"}), 403
    
    text = clean_text((request.get_json(silent=True) or {}).get("text", ""))
    if text:
        db.session.add(HelpMessage(user_id=user.id, text=text, is_application=False, channel="admin"))
        db.session.commit()
        return jsonify({"ok": True})
    return jsonify({"error": "empty"}), 400

@app.route("/help_chat/delete/<int:msg_id>", methods=["POST"])
def help_chat_delete(msg_id):
    user = get_current_user()
    if not user or user.role not in ["owner", "co_owner", "admin"]:
        return jsonify({"error": "denied"}), 403
        
    msg = db.session.get(HelpMessage, msg_id)
    if not msg or msg.channel != "admin": return jsonify({"error": "not found"}), 404
    
    db.session.delete(msg)
    db.session.commit()
    return jsonify({"ok": True})

@app.route("/help_chat/pin/<int:msg_id>", methods=["POST"])
def help_chat_pin(msg_id):
    user = get_current_user()
    if not user or user.role not in ["owner", "co_owner", "admin"]:
        return jsonify({"error": "denied"}), 403
        
    msg = db.session.get(HelpMessage, msg_id)
    if not msg or msg.channel != "admin": return jsonify({"error": "not found"}), 404
    
    msg.is_pinned = not msg.is_pinned
    db.session.commit()
    return jsonify({"ok": True, "pinned": msg.is_pinned})

# ============================================================
# Роуты: ОБЪЯВЛЕНИЯ (отдельный канал)
# ============================================================
@app.route("/announcements")
def announcements():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    return render_template("announcements.html", user=user)

@app.route("/announcements/messages")
def announcements_messages():
    user = get_current_user()
    if not user: return jsonify([])
    msgs = HelpMessage.query.filter(
        HelpMessage.channel == "announcements",
        HelpMessage.id > request.args.get("since", 0, type=int)
    ).order_by(HelpMessage.id.asc()).all()
    result = []
    for m in msgs:
        result.append({
            "id": m.id, "username": html.escape(m.user.username or "", quote=True), "lastname": html.escape(m.user.lastname or "", quote=True),
            "user_id": m.user.id, "role": m.user.role, "text": m.text,
            "time": m.created_at.strftime("%H:%M"), "is_pinned": m.is_pinned
        })
    return jsonify(result)

@app.route("/announcements/send", methods=["POST"])
def announcements_send():
    user = get_current_user()
    if not user or user.role not in ["owner", "co_owner", "admin", "moderator"]:
        return jsonify({"error": "denied"}), 403
    text = clean_text((request.get_json(silent=True) or {}).get("text", ""))
    if text:
        db.session.add(HelpMessage(
            user_id=user.id, text=text, is_application=False,
            channel="announcements", status="new"
        ))
        db.session.commit()
        return jsonify({"ok": True})
    return jsonify({"error": "empty"}), 400

@app.route("/announcements/delete/<int:msg_id>", methods=["POST"])
def announcements_delete(msg_id):
    user = get_current_user()
    if not user or user.role not in ["owner", "co_owner", "admin", "moderator"]:
        return jsonify({"error": "denied"}), 403
    msg = db.session.get(HelpMessage, msg_id)
    if not msg or msg.channel != "announcements":
        return jsonify({"error": "not found"}), 404
    db.session.delete(msg)
    db.session.commit()
    return jsonify({"ok": True})

@app.route("/announcements/pin/<int:msg_id>", methods=["POST"])
def announcements_pin(msg_id):
    user = get_current_user()
    if not user or user.role not in ["owner", "co_owner", "admin", "moderator"]:
        return jsonify({"error": "denied"}), 403
    msg = db.session.get(HelpMessage, msg_id)
    if not msg or msg.channel != "announcements":
        return jsonify({"error": "not found"}), 404
    msg.is_pinned = not msg.is_pinned
    db.session.commit()
    return jsonify({"ok": True, "pinned": msg.is_pinned})

@app.route("/administration")
def administration():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    owner = User.query.filter_by(role="owner").first()
    staff = User.query.filter(User.role.in_(["co_owner", "admin", "moderator"])).order_by(User.id).all()
    return render_template("administration.html", owner=owner, staff=staff)

@app.route("/owner/transfer", methods=["POST"])
@limiter.limit("3 per hour", methods=["POST"])
def owner_transfer():
    owner = get_current_user()
    if not owner or owner.role != "owner":
        return jsonify({"error": "Только действующий владелец может передать права."}), 403

    purpose = "owner_transfer"
    action = request.form.get("action", "start")

    if action == "start":
        try:
            target_id = int(request.form.get("target_id", ""))
        except (TypeError, ValueError):
            flash("Укажи корректный ID пользователя.", "error")
            return redirect(url_for("administration"))

        target = db.session.get(User, target_id)
        if not target or target.id == owner.id or target.role == "system" or target.is_banned:
            flash("Такого доступного пользователя нет.", "error")
            return redirect(url_for("administration"))
        if not owner.email or not owner.email_verified:
            flash("Перед передачей прав подтверди свою почту в профиле.", "error")
            return redirect(url_for("administration"))
        if not email_configured():
            flash("Почтовый сервер не настроен. Передача прав пока недоступна.", "error")
            return redirect(url_for("administration"))
        try:
            ok, message = issue_email_code(owner, purpose=purpose, yandex_id=str(target.id))
            flash(message, "success" if ok else "error")
        except Exception:
            flash("Не удалось отправить код подтверждения.", "error")
        return redirect(url_for("administration"))

    if action == "confirm":
        record = EmailCode.query.filter_by(user_id=owner.id, purpose=purpose).first()
        if not record:
            flash("Сначала запроси код передачи прав.", "error")
            return redirect(url_for("administration"))
        try:
            target_id = int(record.yandex_id or "")
        except (TypeError, ValueError):
            db.session.delete(record)
            db.session.commit()
            flash("Запрос передачи повреждён. Начни заново.", "error")
            return redirect(url_for("administration"))

        ok, message = verify_email_code(owner, purpose, request.form.get("code", ""))
        if not ok:
            flash(message, "error")
            return redirect(url_for("administration"))

        try:
            # Повторно проверяем обе записи непосредственно перед сменой владельца.
            current_owner = User.query.filter_by(role="owner").with_for_update().first()
            target = db.session.get(User, target_id)
            if not current_owner or current_owner.id != owner.id:
                db.session.rollback()
                flash("Владелец уже изменился. Передача отменена.", "error")
                return redirect(url_for("administration"))
            if not target or target.id == owner.id or target.role == "system" or target.is_banned:
                db.session.rollback()
                flash("Получатель больше не подходит для передачи прав.", "error")
                return redirect(url_for("administration"))
            target.role = "owner"
            current_owner.role = "user"
            db.session.add(ActionLog(user_id=current_owner.id, action=f"Передал права владельца пользователю {target.username} (ID {target.id})"))
            db.session.commit()
            flash(f"Права владельца переданы пользователю {target.username}.", "success")
        except Exception:
            db.session.rollback()
            app.logger.exception("Ошибка передачи прав владельца")
            flash("Не удалось завершить передачу. Попробуй ещё раз.", "error")
        return redirect(url_for("administration"))

    flash("Неизвестное действие.", "error")
    return redirect(url_for("administration"))


@app.route("/logs")
def logs():
    user = get_current_user()
    if not user or user.role not in ["owner", "co_owner", "admin", "moderator"]: return redirect(url_for("profile"))
    return render_template("logs.html", logs=ActionLog.query.order_by(ActionLog.id.desc()).limit(100).all())

# ============================================================
# Роуты: Медиа (Список чатов и сам чат)
# ============================================================
@app.route("/chat_sibiria")
def chat_sibiria():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    sys_user = db.session.get(User, SYSTEM_USER_ID)
    sys_dialog = Dialog.query.filter(or_(
        and_(Dialog.user1_id == user.id, Dialog.user2_id == SYSTEM_USER_ID),
        and_(Dialog.user1_id == SYSTEM_USER_ID, Dialog.user2_id == user.id)
    )).first()
    return render_template("media_list.html", sys_dialog=sys_dialog)

@app.route("/media_chat")
def media_chat():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    pinned = Message.query.filter_by(is_pinned=True).order_by(Message.id.desc()).all()
    return render_template("media.html", user=user, pinned=pinned)

@app.route("/chat_sibiria/messages")
def chat_messages():
    user = get_current_user()
    if not user: return jsonify([])
    msgs = Message.query.filter(Message.id > request.args.get("since", 0, type=int)).order_by(Message.id.asc()).all()
    result = []
    for m in msgs:
        reply_user = m.reply_to.user.username if m.reply_to else None
        reply_text = m.reply_to.text[:50] + "..." if m.reply_to and len(m.reply_to.text) > 50 else (m.reply_to.text if m.reply_to else None)
        result.append({
            "id": m.id, "username": html.escape(m.user.username or "", quote=True), "lastname": html.escape(m.user.lastname or "", quote=True), "user_id": m.user.id,
            "role": m.user.role, "text": m.text, "time": m.created_at.strftime("%H:%M"),
            "is_edited": m.is_edited, "is_pinned": m.is_pinned, "reply_user": reply_user, "reply_text": reply_text,
            "can_delete": (m.user_id == user.id or user.role in ["owner", "co_owner", "admin", "moderator"]),
            "can_pin": user.role in ["owner", "co_owner", "admin", "moderator"], "can_edit": (m.user_id == user.id)
        })
    return jsonify(result)

@app.route("/chat_sibiria/send", methods=["POST"])
def chat_send():
    user = get_current_user()
    if not user: return jsonify({"error": "auth"}), 401
    if user.is_muted(): return jsonify({"error": "muted"}), 403
    payload = request.get_json(silent=True) or {}
    text = clean_text(payload.get("text", ""))
    if text:
        reply_to_id = payload.get("reply_to_id")
        if reply_to_id is not None:
            try:
                reply_to_id = int(reply_to_id)
            except (TypeError, ValueError):
                return jsonify({"error": "invalid_reply"}), 400
            if not db.session.get(Message, reply_to_id):
                return jsonify({"error": "invalid_reply"}), 400
        db.session.add(Message(user_id=user.id, text=text, reply_to_id=reply_to_id))
        db.session.commit()
        return jsonify({"ok": True})
    return jsonify({"error": "empty"}), 400

@app.route("/chat_sibiria/edit/<int:msg_id>", methods=["POST"])
def chat_edit(msg_id):
    user = get_current_user()
    msg = db.session.get(Message, msg_id)
    if user and msg and msg.user_id == user.id:
        new_text = clean_text((request.get_json(silent=True) or {}).get("text", ""))
        if new_text:
            msg.text = new_text
            msg.is_edited = True
            db.session.commit()
            return jsonify({"ok": True})
    return jsonify({"error": "denied"}), 403

@app.route("/chat_sibiria/delete/<int:msg_id>", methods=["POST"])
def chat_delete(msg_id):
    user = get_current_user()
    msg = db.session.get(Message, msg_id)
    if user and msg and (msg.user_id == user.id or user.role in ["owner", "co_owner", "admin", "moderator"]):
        db.session.delete(msg)
        db.session.commit()
        return jsonify({"ok": True})
    return jsonify({"error": "denied"}), 403

@app.route("/chat_sibiria/pin/<int:msg_id>", methods=["POST"])
def chat_pin(msg_id):
    user = get_current_user()
    msg = db.session.get(Message, msg_id)
    if user and msg and user.role in ["owner", "co_owner", "admin", "moderator"]:
        msg.is_pinned = not msg.is_pinned
        db.session.commit()
        return jsonify({"ok": True, "pinned": msg.is_pinned})
    return jsonify({"error": "denied"}), 403

# ============================================================
# Роуты: Личные Чаты (ЛС)
# ============================================================
@app.route("/chats/new")
def chats_new():
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    users = User.query.filter(User.role.in_(["owner", "co_owner", "admin", "moderator"]), User.id != user.id, User.is_banned == False).order_by(User.username).all()
    return render_template("chats_new.html", users=users)

@app.route("/chats/start/<int:target_id>")
def chats_start(target_id):
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    target = db.session.get(User, target_id)
    if not target or target.id == user.id or target.is_banned:
        flash("Пользователь не найден", "error")
        return redirect(url_for("profile"))
    d = get_or_create_dialog(user.id, target.id)
    return redirect(url_for("chat_dialog", dialog_id=d.id))

@app.route("/chats/<int:dialog_id>")
def chat_dialog(dialog_id):
    user = get_current_user()
    if not user: return redirect(url_for("login"))
    d = db.session.get(Dialog, dialog_id)
    if not d or user.id not in [d.user1_id, d.user2_id]:
        flash("Диалог не найден", "error")
        return redirect(url_for("administration"))
        
    other_id = d.user2_id if d.user1_id == user.id else d.user1_id
    other_user = db.session.get(User, other_id)
    PrivateMessage.query.filter_by(dialog_id=d.id, is_read=False).filter(PrivateMessage.sender_id != user.id).update({"is_read": True})
    db.session.commit()
    pinned = PrivateMessage.query.filter_by(dialog_id=d.id, is_pinned=True).order_by(PrivateMessage.id.desc()).all()
    return render_template("chat_dialog.html", dialog=d, other_user=other_user, user=user, pinned=pinned)

@app.route("/chats/<int:dialog_id>/messages")
def chat_dialog_messages(dialog_id):
    user = get_current_user()
    if not user: return jsonify([])
    d = get_user_dialog(dialog_id, user)
    if not d: return jsonify([])

    msgs = PrivateMessage.query.filter(PrivateMessage.dialog_id == d.id, PrivateMessage.id > request.args.get("since", 0, type=int)).order_by(PrivateMessage.id.asc()).all()
    result = []
    for m in msgs:
        reply_user = m.reply_to.sender.username if m.reply_to else None
        reply_text = m.reply_to.text[:50] + "..." if m.reply_to and len(m.reply_to.text) > 50 else (m.reply_to.text if m.reply_to else None)
        result.append({
            "id": m.id, "sender_id": m.sender_id, "text": m.text, "time": m.created_at.strftime("%H:%M"),
            "is_mine": m.sender_id == user.id, "is_edited": m.is_edited, "is_pinned": m.is_pinned,
            "reply_user": reply_user, "reply_text": reply_text, 
            "can_pin": user.role in ["owner", "co_owner", "admin", "moderator"] and m.sender_id != SYSTEM_USER_ID, 
            "can_edit": m.sender_id == user.id
        })
    return jsonify(result)

@app.route("/chats/<int:dialog_id>/send", methods=["POST"])
def chat_dialog_send(dialog_id):
    user = get_current_user()
    if not user or user.is_muted(): return jsonify({"error": "denied"}), 403
    d = get_user_dialog(dialog_id, user)
    if not d: return jsonify({"error": "denied"}), 403

    other_id = d.user2_id if d.user1_id == user.id else d.user1_id
    if other_id == SYSTEM_USER_ID:
        return jsonify({"error": "system_protected"}), 403

    payload = request.get_json(silent=True) or {}
    text = clean_text(payload.get("text", ""))
    if text:
        reply_to_id = payload.get("reply_to_id")
        if reply_to_id is not None:
            try:
                reply_to_id = int(reply_to_id)
            except (TypeError, ValueError):
                return jsonify({"error": "invalid_reply"}), 400
            reply = db.session.get(PrivateMessage, reply_to_id)
            if not reply or reply.dialog_id != d.id:
                return jsonify({"error": "invalid_reply"}), 400
        db.session.add(PrivateMessage(dialog_id=d.id, sender_id=user.id, text=text, reply_to_id=reply_to_id))
        db.session.commit()
        return jsonify({"ok": True})
    return jsonify({"error": "empty"}), 400

@app.route("/chats/<int:dialog_id>/edit/<int:msg_id>", methods=["POST"])
def chat_dialog_edit(dialog_id, msg_id):
    user = get_current_user()
    d = get_user_dialog(dialog_id, user)
    if not d: return jsonify({"error": "denied"}), 403
    msg = PrivateMessage.query.filter_by(id=msg_id, dialog_id=d.id).first()
    if user and msg and msg.sender_id == user.id:
        new_text = clean_text((request.get_json(silent=True) or {}).get("text", ""))
        if new_text:
            msg.text = new_text
            msg.is_edited = True
            db.session.commit()
            return jsonify({"ok": True})
    return jsonify({"error": "denied"}), 403

@app.route("/chats/<int:dialog_id>/delete/<int:msg_id>", methods=["POST"])
def chat_dialog_delete(dialog_id, msg_id):
    user = get_current_user()
    d = get_user_dialog(dialog_id, user)
    if not d: return jsonify({"error": "denied"}), 403
    msg = PrivateMessage.query.filter_by(id=msg_id, dialog_id=d.id).first()
    if user and msg and (msg.sender_id == user.id or user.role in ["owner", "co_owner", "admin", "moderator"]) and msg.sender_id != SYSTEM_USER_ID:
        db.session.delete(msg)
        db.session.commit()
        return jsonify({"ok": True})
    return jsonify({"error": "denied"}), 403

@app.route("/chats/<int:dialog_id>/pin/<int:msg_id>", methods=["POST"])
def chat_dialog_pin(dialog_id, msg_id):
    user = get_current_user()
    d = get_user_dialog(dialog_id, user)
    if not d: return jsonify({"error": "denied"}), 403
    msg = PrivateMessage.query.filter_by(id=msg_id, dialog_id=d.id).first()
    if user and msg and user.role in ["owner", "co_owner", "admin", "moderator"] and msg.sender_id != SYSTEM_USER_ID:
        msg.is_pinned = not msg.is_pinned
        db.session.commit()
        return jsonify({"ok": True, "pinned": msg.is_pinned})
    return jsonify({"error": "denied"}), 403

@app.route("/api/unread")
def api_unread():
    user = get_current_user()
    if not user: return jsonify({"count": 0})
    count = db.session.query(PrivateMessage).join(Dialog).filter(
        or_(Dialog.user1_id == user.id, Dialog.user2_id == user.id), PrivateMessage.sender_id != user.id, PrivateMessage.is_read == False
    ).count()
    return jsonify({"count": count})

@app.route("/health")
def health():
    return {"status": "ok"}, 200

# Каталог мастеров. Изменять данные и загружать изображения может только владелец.
def master_json(item):
    return {"id":item.id,"full_name":item.full_name,"description":item.description or "",
            "link":item.link or "","phone":item.phone or "","avatar":item.avatar or "",
            "category_id":item.category_id}

def require_master_admin():
    actor=get_current_user()
    if not actor:return None,(jsonify({"error":"Требуется авторизация"}),401)
    if actor.role!="owner":return None,(jsonify({"error":"Управление доступно только владельцу"}),403)
    return actor,None

def valid_master_link(value):
    value=(value or "").strip()
    if value and not re.match(r"^https?://",value,re.IGNORECASE):raise ValueError("Ссылка должна начинаться с https:// или http://")
    if len(value)>500:raise ValueError("Ссылка слишком длинная")
    return value

def valid_master_phone(value):
    value=(value or "").strip()
    if value and (len(value)>40 or not re.fullmatch(r"[+0-9() .-]+",value) or sum(ch.isdigit() for ch in value)<5):
        raise ValueError("Проверь номер телефона: используй цифры, +, пробелы, скобки или дефисы")
    return value

def master_category_json(item):
    return {"id":item.id,"name":item.name,"position":item.position}

@app.route("/api/master-categories",methods=["GET","POST"])
def api_master_categories():
    if request.method == "GET":
        if not get_current_user():return jsonify({"error":"Требуется авторизация"}),401
        items=MasterCategory.query.order_by(MasterCategory.position.asc(),MasterCategory.id.asc()).all()
        return jsonify([master_category_json(x) for x in items])
    actor,error=require_master_admin()
    if error:return error
    data=request.get_json(silent=True) or {}
    name=(data.get("name") or "").strip()
    if not name or len(name)>80:return jsonify({"error":"Название раздела должно содержать от 1 до 80 символов"}),400
    if MasterCategory.query.filter(db.func.lower(MasterCategory.name)==name.lower()).first():
        return jsonify({"error":"Раздел с таким названием уже существует"}),409
    position=(db.session.query(db.func.max(MasterCategory.position)).scalar() or -1)+1
    item=MasterCategory(name=name,position=position)
    db.session.add(item);db.session.commit()
    return jsonify(master_category_json(item)),201

@app.route("/api/master-categories/<int:category_id>",methods=["PATCH","DELETE"])
def api_master_category_item(category_id):
    actor,error=require_master_admin()
    if error:return error
    item=db.session.get(MasterCategory,category_id)
    if not item:return jsonify({"error":"Раздел не найден"}),404
    if request.method == "PATCH":
        data=request.get_json(silent=True) or {}
        name=(data.get("name") or "").strip()
        if not name or len(name)>80:return jsonify({"error":"Название раздела должно содержать от 1 до 80 символов"}),400
        duplicate=MasterCategory.query.filter(db.func.lower(MasterCategory.name)==name.lower(),MasterCategory.id!=item.id).first()
        if duplicate:return jsonify({"error":"Раздел с таким названием уже существует"}),409
        item.name=name;db.session.commit()
        return jsonify(master_category_json(item))
    if MasterCategory.query.count()<=1:return jsonify({"error":"Нельзя удалить последний раздел. Сначала создайте другой."}),409
    if Master.query.filter_by(category_id=item.id).first():
        return jsonify({"error":"В этом разделе ещё есть мастера. Сначала переместите их в другой раздел."}),409
    db.session.delete(item);db.session.commit()
    return jsonify({"ok":True})

@app.route("/api/masters",methods=["GET"])
def api_masters_list():
    if not get_current_user():return jsonify({"error":"Требуется авторизация"}),401
    return jsonify([master_json(x) for x in Master.query.order_by(Master.created_at.desc(), Master.id.desc()).all()])

@app.route("/api/masters/upload",methods=["POST"])
def api_master_upload():
    actor,error=require_master_admin()
    if error:return error
    uploaded=request.files.get("avatar")
    if not uploaded or not uploaded.filename:return jsonify({"error":"Выбери изображение"}),400
    try:
        from io import BytesIO
        raw=uploaded.stream.read(3*1024*1024+1)
        if not raw or len(raw)>3*1024*1024:raise ValueError("Размер изображения — не более 3 МБ")
        with Image.open(BytesIO(raw)) as source:
            if source.format not in {"JPEG","PNG","WEBP"}:raise ValueError("Поддерживаются JPG, PNG и WebP")
            source.verify()
        with Image.open(BytesIO(raw)) as source:
            if source.width<32 or source.height<32 or source.width*source.height>20_000_000:raise ValueError("Недопустимые размеры изображения")
            image=ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"),(640,640),method=Image.Resampling.LANCZOS)
            filename=secrets.token_hex(16)+".webp"
            temp=os.path.join(MASTER_AVATAR_FOLDER,"."+filename+".tmp")
            image.save(temp,format="WEBP",quality=82,method=5)
            os.replace(temp,os.path.join(MASTER_AVATAR_FOLDER,filename))
        return jsonify({"avatar":url_for("master_avatar",filename=filename)})
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError,ValueError) as error:
        msg=str(error) if isinstance(error,ValueError) else "Не удалось прочитать изображение. Выбери JPG, PNG или WebP."
        return jsonify({"error":msg}),415

@app.route("/master-avatars/<path:filename>")
def master_avatar(filename):
    if not re.fullmatch(r"[a-f0-9]{32}\.webp",filename):return "",404
    if not os.path.isfile(os.path.join(MASTER_AVATAR_FOLDER,filename)):return "",404
    response=send_from_directory(MASTER_AVATAR_FOLDER,filename,mimetype="image/webp",max_age=3600)
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["Content-Security-Policy"]="default-src 'none'; sandbox"
    return response

@app.route("/api/masters",methods=["POST"])
def api_master_create():
    actor,error=require_master_admin()
    if error:return error
    data=request.get_json(silent=True) or {}
    name=(data.get("full_name") or "").strip()
    description=(data.get("description") or "").strip()
    avatar=(data.get("avatar") or "").strip()
    try:
        link=valid_master_link(data.get("link"))
        phone=valid_master_phone(data.get("phone"))
    except ValueError as error:return jsonify({"error":str(error)}),400
    if not name or len(name)>120:return jsonify({"error":"Укажи имя и фамилию (до 120 символов)"}),400
    if len(description)>3000:return jsonify({"error":"Описание — не более 3000 символов"}),400
    if avatar and not re.fullmatch(r"/master-avatars/[a-f0-9]{32}\.webp",avatar):return jsonify({"error":"Некорректная аватарка"}),400
    try:
        category_id=int(data.get("category_id") or 0)
    except (TypeError,ValueError):
        return jsonify({"error":"Выбери раздел для мастера"}),400
    category=db.session.get(MasterCategory,category_id)
    if not category:return jsonify({"error":"Выбранный раздел не найден"}),400
    item=Master(full_name=name,description=description,link=link,phone=phone,avatar=avatar or None,category_id=category.id)
    db.session.add(item);db.session.commit()
    return jsonify(master_json(item)),201

@app.route("/api/masters/<int:master_id>",methods=["PATCH"])
def api_master_update(master_id):
    actor,error=require_master_admin()
    if error:return error
    item=db.session.get(Master,master_id)
    if not item:return jsonify({"error":"Мастер не найден"}),404
    data=request.get_json(silent=True) or {}
    name=(data.get("full_name",item.full_name) or "").strip()
    description=(data.get("description",item.description) or "").strip()
    avatar=(data.get("avatar",item.avatar) or "").strip()
    try:
        link=valid_master_link(data.get("link",item.link))
        phone=valid_master_phone(data.get("phone",item.phone))
    except ValueError as error:return jsonify({"error":str(error)}),400
    if not name or len(name)>120:return jsonify({"error":"Укажи имя и фамилию (до 120 символов)"}),400
    if len(description)>3000:return jsonify({"error":"Описание — не более 3000 символов"}),400
    if avatar and not re.fullmatch(r"/master-avatars/[a-f0-9]{32}\.webp",avatar):return jsonify({"error":"Некорректная аватарка"}),400
    try:
        category_id=int(data.get("category_id",item.category_id) or 0)
    except (TypeError,ValueError):
        return jsonify({"error":"Выбери раздел для мастера"}),400
    category=db.session.get(MasterCategory,category_id)
    if not category:return jsonify({"error":"Выбранный раздел не найден"}),400
    old=item.avatar
    item.full_name,item.description,item.link,item.phone,item.avatar=name,description,link,phone,avatar or None
    item.category_id=category.id
    db.session.commit()
    if old and old!=item.avatar:
        old_name=os.path.basename(old)
        if re.fullmatch(r"[a-f0-9]{32}\.webp",old_name):
            try:os.remove(os.path.join(MASTER_AVATAR_FOLDER,old_name))
            except FileNotFoundError:pass
    return jsonify(master_json(item))

@app.route("/api/masters/<int:master_id>",methods=["DELETE"])
def api_master_delete(master_id):
    actor,error=require_master_admin()
    if error:return error
    item=db.session.get(Master,master_id)
    if not item:return jsonify({"error":"Мастер не найден"}),404
    old=item.avatar
    db.session.delete(item);db.session.commit()
    if old:
        old_name=os.path.basename(old)
        if re.fullmatch(r"[a-f0-9]{32}\.webp",old_name):
            try:os.remove(os.path.join(MASTER_AVATAR_FOLDER,old_name))
            except FileNotFoundError:pass
    return jsonify({"ok":True})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 3000)), debug=False)
