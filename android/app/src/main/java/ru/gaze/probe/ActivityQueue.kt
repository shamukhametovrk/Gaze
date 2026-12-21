package ru.gaze.probe

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteFullException
import android.database.sqlite.SQLiteOpenHelper
import java.security.MessageDigest

data class QueueCounts(val pending: Int, val lost: Int, val rejected: Int)

class ActivityQueue(context: Context) : SQLiteOpenHelper(context.applicationContext, "activity_queue.db", null, 1) {
    private val lock = Any()
    override fun onConfigure(db: SQLiteDatabase) { super.onConfigure(db); db.setMaximumSize((10_000_000L / db.pageSize) * db.pageSize) }
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE samples(id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, collector TEXT NOT NULL, package TEXT NOT NULL, started INTEGER NOT NULL, ended INTEGER NOT NULL, revision INTEGER NOT NULL, final INTEGER NOT NULL, interval_id TEXT NOT NULL, end_reason TEXT NOT NULL, UNIQUE(scope,collector,interval_id,revision))")
        db.execSQL("CREATE TABLE journal(id INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, reason TEXT NOT NULL)")
        db.execSQL("CREATE TABLE totals(kind TEXT PRIMARY KEY, value INTEGER NOT NULL)")
        db.execSQL("INSERT INTO totals VALUES('lost',0),('rejected',0)")
    }
    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {}

    fun add(session: Session, sample: Sample) = synchronized(lock) {
        val db = writableDatabase
        val row = values(session, sample)
        while (true) {
            try {
                db.insertWithOnConflict("samples", null, row, SQLiteDatabase.CONFLICT_IGNORE)
                break
            } catch (full: SQLiteFullException) {
                // A full device is not a full queue. Never drain it for unrelated disk failures.
                if (db.pageSize * android.database.DatabaseUtils.longForQuery(db, "PRAGMA page_count", null)
                    < db.maximumSize - db.pageSize) throw full
                db.beginTransaction()
                try {
                    if (db.delete("samples", "id=(SELECT min(id) FROM samples)", null) == 0) throw full
                    db.execSQL("UPDATE totals SET value=value+1 WHERE kind='lost'")
                    db.setTransactionSuccessful()
                } finally {
                    db.endTransaction()
                }
            }
        }
    }

    fun pending(session: Session, limit: Int): List<Sample> = synchronized(lock) {
        if (limit <= 0) return@synchronized emptyList()
        readableDatabase.rawQuery("SELECT package,started,ended,revision,final,interval_id,end_reason FROM samples WHERE scope=? AND collector=? ORDER BY id LIMIT ?", arrayOf(scope(session), session.collectorId, limit.toString())).use { c ->
            buildList { while (c.moveToNext()) add(Sample(c.getString(0), c.getLong(1), c.getLong(2), c.getInt(3), c.getInt(4) != 0, c.getString(5), c.getString(6))) }
        }
    }
    fun settle(session: Session, accepted: List<Sample>, rejected: List<Sample>, reason: String = "invalid_event") = synchronized(lock) {
        val db = writableDatabase
        val owner = scope(session)
        db.beginTransaction()
        try {
            fun delete(s: Sample) = db.delete("samples", "scope=? AND collector=? AND interval_id=? AND revision=?", arrayOf(owner, session.collectorId, s.intervalId, s.revision.toString()))
            accepted.forEach(::delete)
            rejected.forEach { s -> if (delete(s) > 0) recordRejection(db, reason) }
            db.setTransactionSuccessful()
        } finally { db.endTransaction() }
    }
    fun clear() = synchronized(lock) { writableDatabase.delete("samples", null, null) }
    fun counts(): QueueCounts = synchronized(lock) {
        val db = readableDatabase
        fun scalar(sql: String, args: Array<String>? = null) = db.rawQuery(sql, args).use { if (it.moveToFirst()) it.getInt(0) else 0 }
        QueueCounts(scalar("SELECT COUNT(*) FROM samples"), scalar("SELECT value FROM totals WHERE kind='lost'"), scalar("SELECT value FROM totals WHERE kind='rejected'"))
    }
    private fun scope(s: Session) = MessageDigest.getInstance("SHA-256").digest((s.server + "\u0000" + s.token).toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }
    private fun values(session: Session, s: Sample) = ContentValues().apply {
        put("scope", scope(session)); put("collector", session.collectorId); put("package", s.packageName); put("started", s.startedAt); put("ended", s.endedAt)
        put("revision", s.revision); put("final", if (s.isFinal) 1 else 0); put("interval_id", s.intervalId); put("end_reason", s.endReason)
    }
    private fun recordRejection(db: SQLiteDatabase, reason: String) {
        db.execSQL("UPDATE totals SET value=value+1 WHERE kind IN ('lost','rejected')")
        db.execSQL("INSERT INTO journal(at,reason) VALUES(?,?)", arrayOf<Any>(System.currentTimeMillis(), reason))
        db.execSQL("DELETE FROM journal WHERE id <= (SELECT max(id) - 1000 FROM journal)")
    }
}
