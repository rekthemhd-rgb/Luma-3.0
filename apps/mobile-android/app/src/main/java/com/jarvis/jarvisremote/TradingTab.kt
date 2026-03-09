package com.jarvis.jarvisremote

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun TradingTab(baseUrl: String, store: TokenStore) {
    val scope = rememberCoroutineScope()
    val api = remember(baseUrl) { JarvisApi(baseUrl) }
    val deviceToken = store.deviceToken

    val config = remember { mutableStateOf<TradeConfigRead?>(null) }
    val status = remember { mutableStateOf<String?>(null) }
    val tradingMode = remember { mutableStateOf("PAPER") }
    val liveToggle = remember { mutableStateOf(false) }

    val backtestInstrument = remember { mutableStateOf("AAPL") }
    val backtestStrategy = remember { mutableStateOf("trend_following") }
    val backtestLookback = remember { mutableStateOf("90") }
    val backtestResult = remember { mutableStateOf<BacktestMetrics?>(null) }

    Column(
        modifier = Modifier
            .padding(16.dp)
            .verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("Jarvis Trading", style = MaterialTheme.typography.titleMedium)

        HudPanel(title = "Trading Mode") {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { tradingMode.value = "BACKTEST" }) { Text("BACKTEST") }
                    Button(onClick = { tradingMode.value = "PAPER" }) { Text("PAPER") }
                    Button(onClick = { tradingMode.value = "LIVE" }) { Text("LIVE") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Live Toggle")
                    Switch(checked = liveToggle.value, onCheckedChange = { liveToggle.value = it })
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = {
                        val token = deviceToken ?: return@Button
                        scope.launch(Dispatchers.IO) {
                            val updated = api.updateTradeConfig(token, TradeConfigUpdate(tradingMode = tradingMode.value, liveToggle = liveToggle.value))
                            withContext(Dispatchers.Main) {
                                config.value = updated
                                status.value = "Config updated"
                            }
                        }
                    }) { Text("Save Config") }
                    Button(onClick = {
                        val token = deviceToken ?: return@Button
                        scope.launch(Dispatchers.IO) {
                            val current = api.getTradeConfig(token)
                            withContext(Dispatchers.Main) {
                                config.value = current
                                if (current != null) {
                                    tradingMode.value = current.tradingMode
                                    liveToggle.value = current.liveToggle
                                }
                            }
                        }
                    }) { Text("Refresh") }
                }
                Button(onClick = {
                    val token = deviceToken ?: return@Button
                    scope.launch(Dispatchers.IO) {
                        val ok = api.confirmLiveTrading(token)
                        withContext(Dispatchers.Main) {
                            status.value = if (ok) "Live confirmed" else "Live confirm failed"
                        }
                    }
                }) { Text("Confirm Live") }
                if (config.value != null) {
                    Text("Current: ${config.value?.tradingMode} / live=${config.value?.liveEnabled}")
                }
            }
        }

        HudPanel(title = "Backtest") {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = backtestInstrument.value,
                    onValueChange = { backtestInstrument.value = it },
                    label = { Text("Instrument") },
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = backtestStrategy.value,
                    onValueChange = { backtestStrategy.value = it },
                    label = { Text("Strategy (trend_following / breakout / mean_reversion)") },
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = backtestLookback.value,
                    onValueChange = { backtestLookback.value = it },
                    label = { Text("Lookback days") },
                    modifier = Modifier.fillMaxWidth(),
                )
                Button(onClick = {
                    val token = deviceToken ?: return@Button
                    val lookback = backtestLookback.value.toIntOrNull() ?: 90
                    scope.launch(Dispatchers.IO) {
                        val result = api.runBacktest(
                            token,
                            BacktestRequest(
                                instrument = backtestInstrument.value,
                                strategyType = backtestStrategy.value,
                                lookbackDays = lookback,
                            ),
                        )
                        withContext(Dispatchers.Main) {
                            backtestResult.value = result
                        }
                    }
                }) { Text("Run Backtest") }
                if (backtestResult.value != null) {
                    val r = backtestResult.value!!
                    Text("Trades: ${r.trades} | Win rate: ${"%.2f".format(r.winRate * 100)}%")
                    Text("Return: ${"%.2f".format(r.totalReturn * 100)}% | Avg: ${"%.2f".format(r.averageReturn * 100)}%")
                    Text("Max DD: ${"%.2f".format(r.maxDrawdown * 100)}%")
                }
            }
        }

        if (status.value != null) {
            Text(status.value!!, color = MaterialTheme.colorScheme.secondary)
        }
        Spacer(modifier = Modifier.height(20.dp))
    }
}
