package com.luma.atlasremote

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters

class ApprovalWorker(
    context: Context,
    params: WorkerParameters,
) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val store = TokenStore(applicationContext)
        val accessToken = store.accessToken ?: return Result.success()
        val baseUrl = inputData.getString("base_url") ?: return Result.success()
        val api = AtlasApi(baseUrl)
        val approvals = api.listApprovals(accessToken)
        if (approvals.isNotEmpty()) {
            NotificationHelper(applicationContext).showApprovalNotification(approvals.size)
        }
        return Result.success()
    }
}
