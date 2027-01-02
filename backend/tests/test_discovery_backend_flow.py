from pathlib import Path
from tempfile import TemporaryDirectory
from django.test import SimpleTestCase
from apps.requirements_mgmt.discovery.sources import Root, SourceIndex
from apps.requirements_mgmt.discovery.trace import link_actions


class BackendFlowTests(SimpleTestCase):
    def test_explicit_registered_route_condition_and_bound_db(self):
        with TemporaryDirectory() as td:
            root=Path(td)
            files={
                "app.py":"""from flask import Flask
from service import lookup
app=Flask(__name__)
@app.get('/catalog')
def catalog():
    if not lookup():
        return None
    return lookup()
""",
                "service.py":"""from records import Entry
def lookup():
    return Entry.objects.filter(name__exact='item').exists()
def untouched():
    return Entry.objects.all().delete()
""",
                "records.py":"""from django.db import models
class Entry(models.Model):
    name=models.CharField(max_length=24,unique=True)
    private_token=models.CharField(max_length=88)
    class Meta:
        db_table='entry'
        constraints=[models.UniqueConstraint(fields=['name'],name='unique_entry')]
""",
            }
            for path,data in files.items():(root/path).write_text(data)
            state={"revision":2,"interaction_trace":{"capture":"chromium","actions":[
                {"handlers":[],"requests":[{"basis":"trusted_event_initiator","request_id":"r1",
                  "method":"GET","path":"/catalog","outcome":"received","status":200}]}]}}
            result=link_actions(SourceIndex([Root(4,"backend",root)]),state)
            flow=result["actions"][0]["requests"][0]["backend_flow"]
            self.assertEqual(flow["rules"][0]["condition"],"not lookup()")
            self.assertEqual(flow["rules"][0]["execution"],"unknown")
            self.assertEqual(len(flow["database"]),1)
            db=flow["database"][0]
            self.assertEqual(db["operation"],"exists")
            self.assertEqual(db["table"],"entry")
            self.assertEqual([x["operation"] for x in db["chain"]],["filter","exists"])
            self.assertEqual(db["fields"][0]["constraints"],{"max_length":24,"unique":True})
            self.assertEqual(db["constraints"][0]["fields"],["name"])
            self.assertEqual(db["deployed_schema"],"unknown")
            self.assertNotIn("private_token",str(flow))
            self.assertNotIn("delete",str(flow))

    def test_unknown_implementation_has_no_fabricated_db(self):
        with TemporaryDirectory() as td:
            root=Path(td)
            (root/"main.py").write_text("from flask import Flask\napp=Flask(__name__)\n@app.get('/x')\ndef x():\n    other.objects.filter(name='x').delete()")
            result=link_actions(SourceIndex([Root(2,"backend",root)]),{"revision":1,"interaction_trace":{"capture":"chromium","actions":[
                {"handlers":[],"requests":[{"basis":"trusted_event_initiator","request_id":"r","method":"GET","path":"/x"}]}]}})
            flow=result["actions"][0]["requests"][0]["backend_flow"]
            self.assertEqual(flow["database"],[])
            self.assertIn("database_access_not_resolved",flow["gaps"])
