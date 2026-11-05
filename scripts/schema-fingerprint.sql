-- Shared by restore-verify.sh (psql) and tessera-db adopt (bound excluded-table array).
SELECT line FROM (
  SELECT 'extension '||extname||' '||extversion AS line FROM pg_extension
  UNION ALL
  SELECT 'table '||c.relname||' kind='||c.relkind::text||coalesce(' options='||c.reloptions::text,'')
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'column '||c.relname||'.'||a.attname||' '||format_type(a.atttypid,a.atttypmod)
         ||CASE WHEN a.attnotnull THEN ' not null' ELSE '' END
         ||CASE WHEN a.attidentity<>'' THEN ' identity='||a.attidentity::text ELSE '' END
         ||CASE WHEN a.attgenerated<>'' THEN ' generated as '||pg_get_expr(d.adbin,d.adrelid)
                WHEN d.adbin IS NOT NULL THEN ' default '||pg_get_expr(d.adbin,d.adrelid) ELSE '' END
    FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
    LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
   WHERE n.nspname='public' AND c.relkind IN ('r','p') AND a.attnum>0 AND NOT a.attisdropped
     AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  -- pg_dump/pg_restore re-parse CHECK text, so the same enum check reads back as
  -- ANY ((ARRAY['a'::varchar])::text[]) on the original and ANY (ARRAY[('a'::varchar)::text])
  -- on a restore. Fold both to the first form so the fingerprint compares meaning.
  SELECT 'constraint '||c.relname||' '||k.conname||' '||
         regexp_replace(regexp_replace(pg_get_constraintdef(k.oid),
           '\(((''[^'']*''::character varying))\)::text', '\1', 'g'),
           'ANY \(ARRAY\[([^\]]*)\]\)', 'ANY ((ARRAY[\1])::text[])', 'g')
    FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE n.nspname='public' AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'index '||t.relname||' '||ic.relname||' valid='||i.indisvalid||' '||pg_get_indexdef(i.indexrelid)
    FROM pg_index i JOIN pg_class ic ON ic.oid=i.indexrelid JOIN pg_class t ON t.oid=i.indrelid
    JOIN pg_namespace n ON n.oid=t.relnamespace
   WHERE n.nspname='public' AND t.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'sequence '||sequencename||' '||data_type::text||' inc='||increment_by||' min='||min_value||' max='||max_value||' cycle='||cycle
    FROM pg_sequences WHERE schemaname='public'
     AND sequencename <> ALL(ARRAY(SELECT x||'_id_seq' FROM unnest(:'excl'::text[]) x))
  UNION ALL
  SELECT 'trigger '||c.relname||' enabled='||t.tgenabled::text||' '||pg_get_triggerdef(t.oid)
    FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
   WHERE NOT t.tgisinternal AND n.nspname='public' AND c.relname <> ALL(:'excl'::text[])
  UNION ALL
  -- Internal trigger names contain OIDs that change on restore; identify them by constraint and event.
  SELECT 'constraint trigger '||kc.relname||'.'||k.conname||' on '||c.relname||' type='||t.tgtype
         ||' function='||p.proname||' enabled='||t.tgenabled::text
    FROM pg_trigger t JOIN pg_constraint k ON k.oid=t.tgconstraint
    JOIN pg_class kc ON kc.oid=k.conrelid JOIN pg_class c ON c.oid=t.tgrelid
    JOIN pg_namespace n ON n.oid=kc.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid
   WHERE t.tgisinternal AND n.nspname='public' AND kc.relname <> ALL(:'excl'::text[])
  UNION ALL
  SELECT 'view '||viewname||' '||regexp_replace(definition,'\s+',' ','g') FROM pg_views WHERE schemaname='public'
  UNION ALL
  SELECT 'function '||regexp_replace(pg_get_functiondef(p.oid),'\s+',' ','g')
    FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
   WHERE n.nspname='public' AND p.prokind IN ('f','p')
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e')
  UNION ALL
  SELECT 'enum '||t.typname||' '||string_agg(e.enumlabel,',' ORDER BY e.enumsortorder)
    FROM pg_type t JOIN pg_enum e ON e.enumtypid=t.oid JOIN pg_namespace n ON n.oid=t.typnamespace
   WHERE n.nspname='public' GROUP BY t.typname
) s ORDER BY line COLLATE "C";
