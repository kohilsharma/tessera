-- Fixture corpus for evidence selection (S01-14). Loaded two ways: into a clone, where the reference TS `selectEvidence` ran
-- over it to write ts_selection_corpus.json, and into a fresh Alembic-head database by tests/test_evidence.py, where the
-- Python port must return the same rows. Ids are md5-derived so both loads agree: story = md5('s:'||slug)::uuid,
-- article = md5('a:'||key)::uuid, publisher = md5('p:'||domain)::uuid.
--
-- Vectors are unit vectors in the plane, theta radians apart; cosine distance is 1 - cos(delta). The wire-copy floor is
-- distance < 0.03, i.e. |delta| < ~0.2456 rad, so 0.01 apart is a copy and 0.3 apart is not.
CREATE FUNCTION pg_temp.vec(theta float8) RETURNS vector LANGUAGE sql AS
$$ SELECT ('[' || cos(theta) || ',' || sin(theta) || repeat(',0', 1022) || ']')::vector $$;

INSERT INTO publishers (id, name, domain) SELECT md5('p:' || d)::uuid, 'Publisher ' || d, d
  FROM unnest(ARRAY['p1.example','p2.example','p3.example','p4.example','p5.example','p6.example']) d;

INSERT INTO stories (id, slug, title, category, "firstSeenAt", "lastSeenAt")
  SELECT md5('s:' || s)::uuid, s, 'Story ' || s, 'technology', '2026-10-01T00:00:00Z', '2026-10-02T00:00:00Z'
  FROM unnest(ARRAY['wire','wire-end','cap','ten','excluded','single','ties','text']) s;

-- key, story, publisher, theta, published, status, body, mode
CREATE TEMP TABLE fx (key text, story text, pub text, theta float8, at timestamptz, status text, body text, mode text);
INSERT INTO fx VALUES
  -- wire: w2 is a copy of w1 and w4 of w3, so the rank pass skips both; w4 is the latest end and is taken first
  ('w1','wire','p1.example',0.00,'2026-10-01T10:00:00Z','auto_accepted','Wire report one.','api_content'),
  ('w2','wire','p2.example',0.01,'2026-10-01T10:30:00Z','auto_accepted','Wire report one.','api_content'),
  ('w3','wire','p3.example',0.60,'2026-10-01T11:00:00Z','auto_accepted','Second report.','licensed_full_text'),
  ('w4','wire','p2.example',0.61,'2026-10-01T12:00:00Z','auto_accepted','Second report.','feed_excerpt'),
  -- wire-end: the latest article is a copy of the earliest, so the forced end falls to the next latest
  ('x1','wire-end','p1.example',0.00,'2026-10-01T10:00:00Z','auto_accepted','Origin text.','api_content'),
  ('x2','wire-end','p2.example',1.00,'2026-10-01T11:00:00Z','auto_accepted','Middle text.','api_content'),
  ('x3','wire-end','p3.example',0.01,'2026-10-01T12:00:00Z','auto_accepted','Origin text.','api_content'),
  -- cap: five from p1 (the earliest among them), so the per-publisher cap of 2 counts the forced end
  ('c1','cap','p1.example',0.30,'2026-10-01T10:00:00Z','auto_accepted','Cap one.','api_content'),
  ('c2','cap','p1.example',0.60,'2026-10-01T10:10:00Z','auto_accepted','Cap two.','api_content'),
  ('c3','cap','p1.example',0.90,'2026-10-01T10:20:00Z','auto_accepted','Cap three.','api_content'),
  ('c4','cap','p1.example',1.20,'2026-10-01T10:30:00Z','auto_accepted','Cap four.','api_content'),
  ('c5','cap','p1.example',1.50,'2026-10-01T10:40:00Z','auto_accepted','Cap five.','api_content'),
  ('c6','cap','p2.example',2.00,'2026-10-01T11:00:00Z','auto_accepted','Cap six.','api_content'),
  ('c7','cap','p3.example',2.50,'2026-10-01T11:30:00Z','auto_accepted','Cap seven.','api_content'),
  -- excluded: pending, whitespace-only, no vector and no text each stay out
  ('e1','excluded','p1.example',0.00,'2026-10-01T10:00:00Z','auto_accepted','Eligible one.','api_content'),
  ('e2','excluded','p2.example',0.50,'2026-10-01T11:00:00Z','auto_accepted','  padded eligible  ','api_content'),
  ('e3','excluded','p3.example',0.20,'2026-10-01T10:30:00Z','pending_review','A pending proposal.','api_content'),
  ('e4','excluded','p4.example',0.30,'2026-10-01T10:40:00Z','auto_accepted',E' \t\n ','api_content'),
  ('e5','excluded','p5.example',0.40,'2026-10-01T10:50:00Z','auto_accepted',NULL,'metadata_only'),
  ('e6','excluded','p6.example',NULL,'2026-10-01T10:55:00Z','auto_accepted','Text but no vector.','api_content'),
  -- single: the sole member is both ends; first write wins
  ('s1','single','p1.example',0.00,'2026-10-01T10:00:00Z','auto_accepted','Alone.','manual_fixture'),
  -- text: the cut lands inside an emoji; JS-only whitespace collapses and \x1c does not; brackets become parentheses
  ('t1','text','p1.example',0.00,'2026-10-01T10:00:00Z','auto_accepted',repeat('a',1499) || chr(128512) || repeat('b',50),'api_content'),
  ('t2','text','p2.example',0.80,'2026-10-01T11:00:00Z','auto_accepted',chr(160) || 'Caf' || chr(233) || chr(8195) || '[sic]' || chr(65279) || 'x' || chr(28) || 'y [A2] ' || repeat(chr(128512) || ' ', 700),'licensed_full_text'),
  ('t3','text','p3.example',1.60,'2026-10-01T12:00:00Z','auto_accepted',repeat('word ', 400),'manual_fixture');
-- ten: twelve articles, two per publisher, each 0.3 rad from the next
INSERT INTO fx SELECT 'n' || i, 'ten', 'p' || (1 + i % 6) || '.example', 0.3 * i,
       timestamptz '2026-10-01T10:00:00Z' + i * interval '7 minutes', 'auto_accepted', 'Report number ' || i, 'api_content'
  FROM generate_series(0, 11) i;
-- ties: both published within one millisecond; JS sees one instant and breaks the tie by id, Postgres still orders by the
-- microsecond. The smaller id gets the later microsecond, so the two orderings disagree.
INSERT INTO fx SELECT 'u' || n, 'ties', 'p' || n || '.example', 0.5 * n,
       CASE WHEN ((md5('a:u1')::uuid < md5('a:u2')::uuid) = (n = 1)) THEN timestamptz '2026-10-01T10:00:00.123999Z' ELSE timestamptz '2026-10-01T10:00:00.123456Z' END,
       'auto_accepted', 'Tie ' || n, 'api_content'
  FROM generate_series(1, 2) n;

INSERT INTO articles (id, "storyId", "storyAssignmentStatus", "publisherId", title, url, "analysisText", "analysisTextMode", "publishedAt", embedding)
  SELECT md5('a:' || key)::uuid, md5('s:' || story)::uuid, status, md5('p:' || pub)::uuid, 'Title ' || key, 'https://' || pub || '/' || key,
         body, mode, at, CASE WHEN theta IS NULL THEN NULL ELSE pg_temp.vec(theta) END
  FROM fx;
