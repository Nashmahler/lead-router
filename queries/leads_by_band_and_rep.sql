-- Leads by score band and rep (nurture leads have no rep: they go to the Nurture queue).
SELECT band,
       COALESCE(owner, team) AS rep_or_queue,
       COUNT(*)              AS leads
FROM leads
GROUP BY band, rep_or_queue
ORDER BY CASE band WHEN 'hot' THEN 1 WHEN 'warm' THEN 2 ELSE 3 END, leads DESC, rep_or_queue;
