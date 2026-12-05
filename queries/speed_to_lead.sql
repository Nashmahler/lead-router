-- Speed-to-lead: minutes from the demo request to the lead being routed, per band.
-- julianday() gives days as a decimal; * 1440 turns it into minutes. Computed by SQLite, not the model.
SELECT band,
       COUNT(*)                                                                   AS leads,
       ROUND(AVG((julianday(routed_at) - julianday(requested_at)) * 1440), 1)     AS avg_minutes,
       ROUND(MIN((julianday(routed_at) - julianday(requested_at)) * 1440), 1)     AS fastest_minutes,
       ROUND(MAX((julianday(routed_at) - julianday(requested_at)) * 1440), 1)     AS slowest_minutes
FROM leads
WHERE routed_at IS NOT NULL
GROUP BY band
ORDER BY CASE band WHEN 'hot' THEN 1 WHEN 'warm' THEN 2 ELSE 3 END;
