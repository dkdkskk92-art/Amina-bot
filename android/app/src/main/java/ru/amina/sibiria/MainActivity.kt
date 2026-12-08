package ru.amina.sibiria

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChatBubbleOutline
import androidx.compose.material.icons.rounded.EmojiEvents
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.PersonOutline
import androidx.compose.material.icons.rounded.Storefront
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private val Ink = Color(0xFF20232B)
private val Blue = Color(0xFF2878D0)
private val GlassWhite = Color(0xBFFFFFFF)
private val Muted = Color(0xFF69717D)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = android.graphics.Color.TRANSPARENT
        window.navigationBarColor = android.graphics.Color.TRANSPARENT
        window.decorView.systemUiVisibility =
            android.view.View.SYSTEM_UI_FLAG_LAYOUT_STABLE or
            android.view.View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or
            android.view.View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        setContent {
            MaterialTheme {
                AminaApp()
            }
        }
    }
}

@Composable
private fun AminaApp() {
    var showPreview by rememberSaveable { mutableStateOf(false) }
    Box(modifier = Modifier.fillMaxSize()) {
        LiquidBackground()
        AnimatedContent(
            targetState = showPreview,
            label = "app-screen",
            transitionSpec = { androidx.compose.animation.fadeIn(tween(260)) togetherWith androidx.compose.animation.fadeOut(tween(160)) }
        ) { preview ->
            if (preview) {
                HomeShell(onExit = { showPreview = false })
            } else {
                LoginScreen(onPreview = { showPreview = true })
            }
        }
    }
}

@Composable
private fun LiquidBackground() {
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(
                Brush.linearGradient(
                    colors = listOf(
                        Color(0xFF9EADB0),
                        Color(0xFFD8D5CC),
                        Color(0xFFA8B9C1),
                        Color(0xFFE6E2D9)
                    )
                )
            )
    ) {
        Box(
            modifier = Modifier
                .size(280.dp)
                .align(Alignment.TopStart)
                .padding(start = 10.dp, top = 80.dp)
                .blur(70.dp)
                .background(Color(0xFF8EA8B5), CircleShape)
        )
        Box(
            modifier = Modifier
                .size(300.dp)
                .align(Alignment.BottomEnd)
                .padding(end = 4.dp, bottom = 70.dp)
                .blur(78.dp)
                .background(Color(0xFFC9BBA8), CircleShape)
        )
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(Color(0x22FFFFFF))
        )
    }
}

@Composable
private fun GlassPanel(
    modifier: Modifier = Modifier,
    radius: Int = 30,
    content: @Composable Column.() -> Unit
) {
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(radius.dp))
            .background(
                Brush.linearGradient(
                    listOf(Color(0xCFFFFFFF), Color(0x8FFFFFFF), Color(0xA8E9F0F4))
                )
            )
            .border(1.dp, Color(0xDFFFFFFF), RoundedCornerShape(radius.dp))
            .padding(22.dp),
        content = content
    )
}

@Composable
private fun LoginScreen(onPreview: () -> Unit) {
    var login by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    var passwordVisible by rememberSaveable { mutableStateOf(false) }
    var message by remember { mutableStateOf("Подключение к аккаунтам сайта появится на следующем этапе разработки.") }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(
                start = 22.dp,
                end = 22.dp,
                top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding() + 26.dp,
                bottom = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding() + 18.dp
            ),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center
    ) {
        Box(
            modifier = Modifier
                .size(82.dp)
                .clip(RoundedCornerShape(28.dp))
                .background(Color(0xBFFFFFFF))
                .border(1.dp, Color.White, RoundedCornerShape(28.dp)),
            contentAlignment = Alignment.Center
        ) {
            Text("A", color = Ink, fontSize = 48.sp, fontWeight = FontWeight.Bold)
        }
        Spacer(Modifier.height(16.dp))
        Text("Amina", color = Ink, fontSize = 42.sp, fontWeight = FontWeight.Bold)
        Text("ТВОЁ ПРОСТРАНСТВО В СИБИРИ", color = Ink.copy(alpha = .65f), fontSize = 11.sp, letterSpacing = 2.sp)
        Spacer(Modifier.height(28.dp))

        GlassPanel(modifier = Modifier.fillMaxWidth()) {
            Text("С возвращением", color = Ink, fontSize = 27.sp, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(6.dp))
            Text("Войди в свой аккаунт Amina-bot", color = Muted, fontSize = 14.sp)
            Spacer(Modifier.height(22.dp))
            GlassInput(value = login, onValueChange = { login = it }, placeholder = "Логин")
            Spacer(Modifier.height(12.dp))
            GlassInput(
                value = password,
                onValueChange = { password = it },
                placeholder = "Пароль",
                password = true,
                passwordVisible = passwordVisible,
                onTogglePassword = { passwordVisible = !passwordVisible }
            )
            Spacer(Modifier.height(16.dp))
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(CircleShape)
                    .background(Color(0x332878D0))
                    .border(1.dp, Color(0x6678AEE8), CircleShape)
                    .clickable { message = "Авторизация будет подключена после подготовки защищённого API сайта." }
                    .padding(vertical = 15.dp),
                contentAlignment = Alignment.Center
            ) {
                Text("Войти", color = Blue, fontSize = 17.sp, fontWeight = FontWeight.Bold)
            }
            Spacer(Modifier.height(14.dp))
            Text(message, color = Muted, fontSize = 12.sp, lineHeight = 17.sp, textAlign = TextAlign.Center)
        }

        Spacer(Modifier.height(18.dp))
        Text(
            "Посмотреть интерфейс приложения",
            modifier = Modifier
                .clip(CircleShape)
                .clickable(onClick = onPreview)
                .background(Color(0x55FFFFFF))
                .border(1.dp, Color(0x99FFFFFF), CircleShape)
                .padding(horizontal = 20.dp, vertical = 12.dp),
            color = Ink,
            fontSize = 13.sp,
            fontWeight = FontWeight.Medium
        )
    }
}

@Composable
private fun GlassInput(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    password: Boolean = false,
    passwordVisible: Boolean = false,
    onTogglePassword: (() -> Unit)? = null
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(19.dp))
            .background(Color(0x77FFFFFF))
            .border(1.dp, Color(0xBFFFFFFF), RoundedCornerShape(19.dp))
            .padding(horizontal = 16.dp, vertical = 16.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        BasicTextField(
            value = value,
            onValueChange = onValueChange,
            modifier = Modifier.weight(1f),
            singleLine = true,
            textStyle = androidx.compose.ui.text.TextStyle(color = Ink, fontSize = 15.sp),
            cursorBrush = SolidColor(Blue),
            keyboardOptions = KeyboardOptions(
                keyboardType = if (password) KeyboardType.Password else KeyboardType.Text,
                imeAction = if (password) ImeAction.Done else ImeAction.Next
            ),
            visualTransformation = if (password && !passwordVisible) PasswordVisualTransformation() else VisualTransformation.None,
            decorationBox = { inner ->
                Box {
                    if (value.isEmpty()) Text(placeholder, color = Muted.copy(alpha = .8f), fontSize = 15.sp)
                    inner()
                }
            }
        )
        if (password && onTogglePassword != null) {
            Spacer(Modifier.width(8.dp))
            Icon(
                imageVector = if (passwordVisible) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                contentDescription = "Показать пароль",
                tint = Muted,
                modifier = Modifier.clickable(onClick = onTogglePassword)
            )
        }
    }
}

private data class TabItem(val title: String, val icon: ImageVector)

@Composable
private fun HomeShell(onExit: () -> Unit) {
    val tabs = listOf(
        TabItem("Главная", Icons.Rounded.Home),
        TabItem("Чаты", Icons.Rounded.ChatBubbleOutline),
        TabItem("Медали", Icons.Rounded.EmojiEvents),
        TabItem("Мастера", Icons.Rounded.Storefront),
        TabItem("Профиль", Icons.Rounded.PersonOutline)
    )
    var selected by rememberSaveable { mutableStateOf(0) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(
                top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding() + 14.dp,
                bottom = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding() + 10.dp
            )
            .padding(horizontal = 16.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column {
                Text("AMINA", color = Ink, fontSize = 13.sp, fontWeight = FontWeight.Bold, letterSpacing = 3.sp)
                Text("Твоё пространство", color = Ink.copy(alpha = .65f), fontSize = 12.sp)
            }
            Text("Выйти", color = Blue, fontSize = 13.sp, modifier = Modifier.clickable(onClick = onExit))
        }

        GlassPanel(modifier = Modifier.fillMaxWidth().weight(1f), radius = 30) {
            AnimatedContent(targetState = selected, label = "tab-content") { tab ->
                Column(
                    modifier = Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(14.dp)
                ) {
                    Text(tabs[tab].title, color = Ink, fontSize = 30.sp, fontWeight = FontWeight.Bold)
                    when (tab) {
                        0 -> {
                            Text("Добро пожаловать в Amina-bot", color = Ink, fontSize = 19.sp, fontWeight = FontWeight.SemiBold)
                            Text("Общение, творчество и люди рядом — в одном пространстве.", color = Muted, fontSize = 14.sp, lineHeight = 20.sp)
                            GlassTile("Общение", "Личные сообщения и общий чат")
                            GlassTile("Медали", "Твои достижения и награды")
                            GlassTile("Мастера Сибири", "Люди и их творчество")
                        }
                        1 -> PlaceholderContent("Личные и общие чаты появятся после подключения API.")
                        2 -> PlaceholderContent("Раздел медалей будет связан с данными твоего аккаунта.")
                        3 -> PlaceholderContent("Каталог мастеров будет загружаться с сайта.")
                        else -> PlaceholderContent("Профиль будет синхронизирован с существующим аккаунтом.")
                    }
                }
            }
        }

        Spacer(Modifier.height(12.dp))
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(CircleShape)
                .background(Color(0xDFFFFFFF))
                .border(1.dp, Color.White, CircleShape)
                .padding(horizontal = 5.dp, vertical = 7.dp),
            horizontalArrangement = Arrangement.SpaceAround,
            verticalAlignment = Alignment.CenterVertically
        ) {
            tabs.forEachIndexed { index, item ->
                val active = selected == index
                val scale by animateFloatAsState(if (active) 1f else .94f, label = "tab-scale")
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .scale(scale)
                        .clip(RoundedCornerShape(22.dp))
                        .background(if (active) Color(0x332878D0) else Color.Transparent)
                        .clickable { selected = index }
                        .padding(vertical = 9.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    Icon(item.icon, contentDescription = item.title, tint = if (active) Blue else Muted, modifier = Modifier.size(21.dp))
                    Text(item.title, color = if (active) Blue else Muted, fontSize = 9.sp, fontWeight = if (active) FontWeight.Bold else FontWeight.Medium, textAlign = TextAlign.Center)
                }
            }
        }
    }
}

@Composable
private fun GlassTile(title: String, description: String) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(22.dp))
            .background(Color(0x66FFFFFF))
            .border(1.dp, Color(0x99FFFFFF), RoundedCornerShape(22.dp))
            .padding(17.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(
            modifier = Modifier.size(42.dp).clip(CircleShape).background(Color(0x332878D0)),
            contentAlignment = Alignment.Center
        ) {
            Icon(Icons.Rounded.Home, contentDescription = null, tint = Blue)
        }
        Spacer(Modifier.width(13.dp))
        Column {
            Text(title, color = Ink, fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
            Text(description, color = Muted, fontSize = 12.sp, lineHeight = 17.sp)
        }
    }
}

@Composable
private fun PlaceholderContent(text: String) {
    GlassTile("Скоро здесь", text)
    Text("Сейчас мы создаём основу приложения. После подключения защищённого API раздел начнёт работать с твоими реальными данными.", color = Muted, fontSize = 13.sp, lineHeight = 19.sp)
}
