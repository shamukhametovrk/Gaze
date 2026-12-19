-- Run after load.py and browser.mjs, before any other requests.
SYSTEM FLUSH LOGS;
SELECT count() AS queries, round(avg(read_rows)) AS mean_rows,
       round(avg(read_bytes)) AS mean_bytes,
       countIf(length(projections)>0) AS projected, median(query_duration_ms) AS median_ms
FROM system.query_log
WHERE query LIKE 'SELECT interval_id,%' AND type='QueryFinish'
  AND event_time >= (SELECT min(ended_at)-INTERVAL 1 SECOND FROM gaze.activity_intervals WHERE source='android');
SELECT sum(bytes_on_disk),sum(rows) FROM system.parts
WHERE active AND table='activity_intervals' AND database='gaze';
SELECT count(),uniqExact(interval_id),uniqExact(collector_id) FROM gaze.activity_intervals WHERE source='android';
