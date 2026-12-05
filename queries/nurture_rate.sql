-- Nurture rate: share of routed leads that scored too low for a rep.
SELECT COUNT(*)                                                         AS leads,
       SUM(band = 'nurture')                                            AS nurture,
       ROUND(100.0 * SUM(band = 'nurture') / NULLIF(COUNT(*), 0), 1)    AS nurture_rate_pct
FROM leads;
