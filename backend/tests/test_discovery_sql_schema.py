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

    def test_static_script_to_sql_link_is_not_runtime_request(self):
        from apps.requirements_mgmt.discovery.trace import link_actions
        from apps.requirements_mgmt.discovery.sources import digest
        with TemporaryDirectory() as td:
            p=Path(td)
            code='function read(path){ return fetch(base + "/rest/v1/" + path); }\nfunction run(){ return read("records?filter=x"); }'
            (p/"app.js").write_text(code)
            (p/"schema.sql").write_text("CREATE TABLE public.records (id int PRIMARY KEY);")
            line=2;col=code.splitlines()[1].index("return")+1
            handler={"basis":"trusted_event_listener","path":"/app.js","sha256":digest(code.encode()),
                "start_line":1,"start_column":1,"end_line":2,"end_column":len(code.splitlines()[1])+1,
                "line":line,"column":col,"symbol":"run"}
            tr=link_actions(SourceIndex([Root(1,"fullstack",p)]),{"revision":1,"interaction_trace":{"capture":"chromium","actions":[
                {"sequence":1,"handlers":[handler],"requests":[]}]}})
            action=tr["actions"][0]
            ref,=action["static_database_links"]
            self.assertEqual(ref["schema"]["table"],"public.records")
            self.assertEqual(ref["execution"],"unknown")
            self.assertEqual(ref["assertion_result"],"not_checked")
            self.assertEqual(action["requests"],[])
            self.assertNotIn("filter=x",str(ref))
            self.assertEqual(len(tr["sql_unlinked_tables"]),1)

    def test_session_upstream_response_context_does_not_create_action(self):
        from apps.requirements_mgmt.discovery.trace import link_actions
        with TemporaryDirectory() as td:
            p=Path(td);(p/"schema.sql").write_text("CREATE TABLE public.records(id int PRIMARY KEY);")
            real={"association":"session_only","transport":"bounded_https_relay","outcome":"upstream_response",
                  "path":"/rest/v1/records","method":"GET","status":200}
            blocked={**real,"outcome":"relay_failed"}
            tr=link_actions(SourceIndex([Root(1,"database",p)]),{"revision":1,
                         "interaction_trace":{"capture":"chromium","actions":[]},
                         "external_api":{"observations":[real,blocked]}})
            a,b=tr["external_api_context"]["observations"]
            self.assertEqual(a["sql_schema"]["basis"],"session_response_rest_table_candidate")
            self.assertEqual(a["sql_schema"]["schema"]["table"],"public.records")
            self.assertEqual(a["sql_schema"]["execution"],"unknown")
            self.assertNotIn("sql_schema",b)
            self.assertEqual(tr["actions"],[])
            self.assertEqual(len(tr["sql_unlinked_tables"]),1)
