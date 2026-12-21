-- Run once in a new, empty benchmark database, after API startup.
INSERT INTO activity_intervals (interval_id, collector_id, source, target_type, target_id, measurement_basis, started_at, ended_at, end_reason, received_at)
WITH toDateTime64(toStartOfDay(now('UTC')),6,'UTC') - INTERVAL 140 DAY
     + toIntervalMicrosecond(intDiv(number,10)*60480000 + (number%10)*1000) AS ts
SELECT reinterpretAsUUID(MD5(toString(number))),
       toUUID(concat('00000000-0000-0000-0000-',leftPad(lower(hex(number%10+1)),12,'0'))),
       'windows_agent','application',concat('app',toString(intDiv(number,10)%50),'.exe'),
       'windows_foreground_process',ts,ts+INTERVAL 60 SECOND,'periodic_flush',ts+INTERVAL 61 SECOND
FROM numbers(2000000);
OPTIMIZE TABLE activity_intervals FINAL;
SELECT count(),uniqExact(interval_id),uniqExact(collector_id),min(started_at),max(ended_at) FROM activity_intervals;
