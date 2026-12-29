from pathlib import Path
from tempfile import TemporaryDirectory
from django.test import SimpleTestCase
from apps.requirements_mgmt.discovery.sql_schema import SQLSchema
from apps.requirements_mgmt.discovery.sources import Root,SourceIndex

class SQLSchemaTests(SimpleTestCase):
    def test_ddl_and_migrations_kept_as_separate_declarations(self):
        with TemporaryDirectory() as td:
            p=Path(td)
            (p/"schema.sql").write_text("""-- actual declaration
CREATE TABLE public.records(
    id bigint PRIMARY KEY,
    name varchar(40) NOT NULL DEFAULT 'not a returned value',
    group_id int REFERENCES public.groups(id) ON DELETE CASCADE,
    UNIQUE (name, group_id)
);
CREATE UNIQUE INDEX records_name_group ON public.records (name, group_id) WHERE group_id IS NOT NULL;
INSERT INTO records(name) VALUES ('private row');
""")
            (p/"migration.sql").write_text("ALTER TABLE public.records ADD COLUMN IF NOT EXISTS visible bool NOT NULL DEFAULT true;\nALTER TABLE public.records ALTER COLUMN name DROP NOT NULL;")
            s=SQLSchema(SourceIndex([Root(1,"database",p)]))
            inv=s.inventory()[0]
            self.assertEqual(inv["table"],"public.records")
            self.assertEqual(inv["deployed_schema"],"unknown")
            col=next(r for r in inv["declarations"] if r.get("field")=="name" and r["kind"]=="column")
            self.assertEqual(col["type"],"varchar(40)")
            self.assertEqual(col["source"]["line"],4)
            self.assertTrue(col["constraints"]["not_null"])
            self.assertTrue(col["constraints"]["default_declared"])
            self.assertNotIn("not a returned value",str(inv))
            self.assertNotIn("private row",str(inv))
            self.assertTrue(any(r.get("conditional") for r in inv["declarations"] if r["kind"]=="unique_index"))
            self.assertTrue(any(r["kind"]=="alter_column" for r in inv["declarations"]))
            self.assertIsNone(s.match_request({"basis":"time_window_only","path":"/rest/v1/records"}))
            self.assertEqual(s.match_request({"basis":"trusted_event_initiator","path":"/rest/v1/records"})["status"],"candidate")
            self.assertEqual(s.match_request({"basis":"trusted_event_initiator","path":"/rest/v1/unknown"})["status"],"unmatched")
    def test_ambiguous_table_never_selected(self):
        with TemporaryDirectory() as td:
            p=Path(td);(p/"schema.sql").write_text("CREATE TABLE first.item(id int);CREATE TABLE second.item(id int);")
            s=SQLSchema(SourceIndex([Root(1,"database",p)]))
            self.assertEqual(s.match_request({"basis":"trusted_event_initiator","path":"/rest/v1/item"})["status"],"ambiguous")
