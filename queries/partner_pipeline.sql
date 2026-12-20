-- Partner pipeline: what each partner registered, how the rules ruled, and leads credited to them.
SELECT r.partner_name                                            AS partner,
       SUM(r.status = 'registered')                              AS accepted,
       SUM(r.status = 'conflict')                                AS conflicts,
       SUM(r.status = 'already_in_pipeline')                     AS already_in_pipeline,
       (SELECT COUNT(*) FROM lead_partner_credit c
        WHERE c.partner_id = r.partner_id)                       AS leads_credited
FROM partner_registrations r
GROUP BY r.partner_id, r.partner_name
ORDER BY accepted DESC, partner;
