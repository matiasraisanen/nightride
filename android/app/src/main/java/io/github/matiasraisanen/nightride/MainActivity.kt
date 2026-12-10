package io.github.matiasraisanen.nightride

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.text.BasicText
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// The Synthwave theme's colours from the terminal player
val Desktop = Color(0xFF262626)
val MenuBar = Color(0xFF00AAAA)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            Column(Modifier.fillMaxSize().background(Desktop).safeDrawingPadding().padding(10.dp)) {
                BasicText(
                    "Nightride FM",
                    Modifier.fillMaxWidth().background(MenuBar).padding(horizontal = 8.dp, vertical = 3.dp),
                    style = TextStyle(color = Color.Black, fontFamily = FontFamily.Monospace, fontSize = 16.sp),
                )
            }
        }
    }
}
