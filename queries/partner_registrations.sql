-- Every registration and the rule that decided it (conflict_with = the registration or lead it collided with).
SELECT r.registration_id, r.partner_name AS partner, a.company_name AS company,
       substr(r.registered_at, 1, 10) AS registered, CASE WHEN r.status = 'registered' THEN substr(r.expires_at, 1, 10) ELSE '' END AS protected_until,
       r.status, COALESCE(r.conflict_with, '') AS conflict_with
FROM partner_registrations r JOIN accounts a ON a.domain = r.domain
ORDER BY r.registered_at, r.registration_id;
