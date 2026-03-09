package com.jarvis.jarvisremote

import android.content.Context
import android.util.Log
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.BufferedInputStream
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.TimeUnit
import java.util.zip.ZipInputStream

data class ModelSpec(
    val language: String,
    val url: String,
    val dirName: String,
)

class VoskModelManager(private val context: Context) {
    private val tag = "VoskModelManager"
    private val client = OkHttpClient.Builder()
        .connectTimeout(30, TimeUnit.SECONDS)
        .readTimeout(120, TimeUnit.SECONDS)
        .writeTimeout(120, TimeUnit.SECONDS)
        .build()
    private val externalModelsDir = File(
        context.getExternalFilesDir(null) ?: context.filesDir,
        "vosk",
    )
    private val internalModelsDir = File(context.filesDir, "vosk")
    private val specs = mapOf(
        "de" to ModelSpec(
            language = "de",
            url = "https://alphacephei.com/vosk/models/vosk-model-de-0.21.zip",
            dirName = "vosk-model-de-0.21",
        ),
        "en" to ModelSpec(
            language = "en",
            url = "https://alphacephei.com/vosk/models/vosk-model-en-us-0.22.zip",
            dirName = "vosk-model-en-us-0.22",
        ),
    )

    fun resolveSpec(language: String): ModelSpec {
        val key = language.lowercase().split("-", limit = 2)[0]
        return specs[key] ?: specs.getValue("en")
    }

    fun isModelReady(language: String): Boolean {
        val spec = resolveSpec(language)
        val external = File(externalModelsDir, spec.dirName)
        val internal = File(internalModelsDir, spec.dirName)
        return markerExists(external) || markerExists(internal)
    }

    fun ensureModel(language: String): File {
        val spec = resolveSpec(language)
        val external = File(externalModelsDir, spec.dirName)
        val internal = File(internalModelsDir, spec.dirName)
        val externalReady = markerExists(external)
        val internalReady = markerExists(internal)
        if (externalReady) {
            return external
        }
        if (internalReady) {
            return internal
        }
        if (!externalModelsDir.exists()) {
            externalModelsDir.mkdirs()
        }
        val zipFile = File(externalModelsDir, "${spec.dirName}.zip")
        try {
            downloadModel(spec.url, zipFile)
            unzip(zipFile, externalModelsDir)
        } catch (ex: Exception) {
            DebugLog.add(tag, "Model download error: ${ex.message}")
            Log.w(tag, "Model download error", ex)
        }
        zipFile.delete()
        if (!markerExists(external) && !markerExists(internal)) {
            val size = if (zipFile.exists()) zipFile.length() else 0L
            val contents = external.listFiles()?.joinToString { it.name } ?: "<none>"
            throw IllegalStateException("Model download failed for ${spec.dirName} size=${size} contents=${contents}")
        }
        return if (markerExists(external)) external else internal
    }

    private fun downloadModel(url: String, outFile: File) {
        DebugLog.add(tag, "Downloading model ${url.takeLast(32)}")
        Log.i(tag, "Downloading model $url")
        val request = Request.Builder().url(url).build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw IllegalStateException("Model download failed: HTTP ${response.code}")
            }
            val body = response.body ?: throw IllegalStateException("Model download missing body")
            outFile.outputStream().use { output ->
                body.byteStream().copyTo(output)
            }
        }
        DebugLog.add(tag, "Model download complete (${outFile.length()} bytes)")
    }

    private fun unzip(zipFile: File, targetDir: File) {
        DebugLog.add(tag, "Unzipping model ${zipFile.name}")
        ZipInputStream(BufferedInputStream(zipFile.inputStream())).use { zis ->
            var entry = zis.nextEntry
            while (entry != null) {
                val outPath = File(targetDir, entry.name)
                if (entry.isDirectory) {
                    outPath.mkdirs()
                } else {
                    outPath.parentFile?.mkdirs()
                    FileOutputStream(outPath).use { out ->
                        zis.copyTo(out)
                    }
                }
                zis.closeEntry()
                entry = zis.nextEntry
            }
        }
    }

    private fun markerExists(dir: File): Boolean {
        return File(dir, "final.mdl").exists() || File(dir, "am/final.mdl").exists()
    }
}

