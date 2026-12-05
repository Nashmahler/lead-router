-- Where the first-touch drafts stand.
SELECT status, COUNT(*) AS drafts
FROM approvals
GROUP BY status
ORDER BY CASE status WHEN 'pending' THEN 1 WHEN 'approved' THEN 2 WHEN 'sent' THEN 3 ELSE 4 END;
