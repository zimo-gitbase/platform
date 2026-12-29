"""Read SQL DDL declarations and migration evidence without executing target SQL.

Declaration order across files is unknown; do not merge contradictory migration
histories into a pretend deployed schema. No row data, literal defaults, or SQL
credentials are returned.
"""
from __future__ import annotations
import re
from collections import defaultdict
import sqlparse
from sqlparse.tokens import Comment

# Conservative identifiers only; quoted exotic identifiers and expression indexes
# are gaps, not guessed equivalents.
IDENT=r'(?:"[A-Za-z_][A-Za-z0-9_]{0,63}"|[A-Za-z_][A-Za-z0-9_]{0,63})'
TABLE=IDENT+r'(?:\s*\.\s*'+IDENT+r')?'
TYPE=r'[A-Za-z_][A-Za-z0-9_]*(?:\s+(?:precision|varying|with(?:out)?\s+time\s+zone))?(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?(?:\[\])?'
MAX_STATEMENTS=3000
MAX_DECLARATIONS=8000


def ident(s):
    return '.'.join(x.strip().strip('"') for x in s.split('.'))


def split_top(text):
    start=0;level=0;quote=None;i=0
    while i<len(text):
        c=text[i]
        if quote:
            if c==quote:
                if i+1<len(text) and text[i+1]==quote:i+=2;continue
                quote=None
        elif c in ("'",'"'):quote=c
        elif c=='(':level+=1
        elif c==')':level-=1
        elif c==',' and level==0:
            yield start,text[start:i];start=i+1
        i+=1
    if level==0 and quote is None:yield start,text[start:]


def closing(text,start):
    level=0;quote=None;i=start
    while i<len(text):
        c=text[i]
        if quote:
            if c==quote:
                if i+1<len(text) and text[i+1]==quote:i+=2;continue
                quote=None
        elif c in ("'",'"'):quote=c
        elif c=='(':level+=1
        elif c==')':
            level-=1
            if level==0:return i
        i+=1
    return None


def fields(value):
    parts=[v.strip() for _,v in split_top(value)]
    return [ident(x) for x in parts] if parts and all(re.fullmatch(IDENT,x) for x in parts) else []


def ref_part(text):
    m=re.search(r'\breferences\s+('+TABLE+r')\s*\(([^()]*)\)',text,re.I)
    if not m:return None
    cols=fields(m[2]);delete=re.search(r'\bon\s+delete\s+(cascade|restrict|set\s+null|set\s+default|no\s+action)\b',text,re.I)
    return {"table":ident(m[1]),"fields":cols,**({"on_delete":delete[1].lower()} if delete else {})} if cols else None


def constraint(text):
    text=re.sub(r'^\s*constraint\s+'+IDENT+r'\s+','',text,flags=re.I)
    m=re.match(r'\s*(primary\s+key|unique|foreign\s+key)\s*\(([^()]*)\)',text,re.I)
    if m:
        cols=fields(m[2]);kind=re.sub(r'\s+','_',m[1].lower())
        if not cols:return None
        out={"kind":kind,"fields":cols}
        if kind=="foreign_key":
            ref=ref_part(text)
            if not ref:return None
            out["references"]=ref
        return out
    if re.match(r'\s*check\s*\(',text,re.I):return {"kind":"check","predicate_present":True}
    return None


def column(text):
    m=re.match(r'\s*('+IDENT+r')\s+('+TYPE+r')(?=\s|,|$)',text,re.I)
    if not m or m[1].strip('"').lower() in {"constraint","primary","unique","foreign","check","exclude","like"}:return None
    name,typ=ident(m[1]),m[2].lower()
    # Strip single-quoted literals before searching keywords.
    rest=re.sub(r"'(?:''|[^'])*'","[literal]",text[m.end():])
    flags={}
    for key,pattern in (("not_null",r'\bnot\s+null\b'),("primary_key",r'\bprimary\s+key\b'),
                        ("unique",r'\bunique\b'),("default_declared",r'\bdefault\b'),("check_declared",r'\bcheck\s*\(')):
        if re.search(pattern,rest,re.I):flags[key]=True
    out={"kind":"column","field":name,"type":typ,"constraints":flags}
    ref=ref_part(rest)
    if ref:out["references"]=ref
    return out


class SQLSchema:
    def __init__(self,index):
        self.tables=defaultdict(list)
        self.gaps=[]
        count=0
        for doc in index.files.values():
            if not doc.path.lower().endswith(".sql"):continue
            if len(doc.text)>1_500_000:
                self.gaps.append({"reason":"sql_parse_budget","source":doc.ref(1,"SQL")});continue
            try:
                statements=sqlparse.parse(doc.text)
            except (sqlparse.exceptions.SQLParseError,RecursionError,ValueError):
                self.gaps.append({"reason":"sql_not_parsed","source":doc.ref(1,"SQL")});continue
            offset=0
            for stmt in statements:
                raw=str(stmt);at=doc.text.find(raw,offset)
                if at<0:
                    self.gaps.append({"reason":"sql_position_unresolved","source":doc.ref(1,"SQL")});continue
                offset=at+len(raw);count+=1
                if count>MAX_STATEMENTS or sum(len(x) for x in self.tables.values())>=MAX_DECLARATIONS:
                    self.gaps.append({"reason":"sql_parse_budget","source":doc.ref(1,"SQL")});return
                text=''.join(''.join('\n' if ch=='\n' else ' ' for ch in t.value) if t.ttype in Comment else t.value for t in stmt.flatten())
                self._statement(doc,text,at)

    def _statement(self,doc,text,at):
        def add(table,decl,pos):
            line=doc.text.count('\n',0,at+pos)+1
            self.tables[(doc.source_id,table)].append({**decl,"source":doc.ref(line,table),
                     "basis":"sql_declaration","deployed_schema":"unknown"})
        def gap(reason,pos):
            self.gaps.append({"reason":reason,"source":doc.ref(doc.text.count('\n',0,at+pos)+1,"SQL")})
        m=re.match(r'\s*create\s+table\s+(?:if\s+not\s+exists\s+)?('+TABLE+r')\s*\(',text,re.I)
        if m:
            table=ident(m[1]);end=closing(text,m.end()-1)
            if end is None:gap("sql_ddl_unresolved",m.start());return
            add(table,{"kind":"create_table"},m.start(1))
            for delta,part in split_top(text[m.end():end]):
                p=m.end()+delta+len(part)-len(part.lstrip())
                c=constraint(part) or column(part)
                if c:add(table,c,p)
                elif part.strip():gap("sql_column_or_constraint_unresolved",p)
            return
        m=re.match(r'\s*alter\s+table\s+(?:if\s+exists\s+)?('+TABLE+r')\s+',text,re.I)
        if m:
            table=ident(m[1])
            for delta,part in split_top(text[m.end():].rstrip().rstrip(';')):
                p=m.end()+delta+len(part)-len(part.lstrip())
                c=re.match(r'\s*add\s+column\s+(?:if\s+not\s+exists\s+)?',part,re.I)
                if c:
                    item=column(part[c.end():])
                    if item:add(table,{**item,"kind":"add_column"},p);continue
                c=re.match(r'\s*add\s+',part,re.I)
                if c:
                    item=constraint(part[c.end():])
                    if item:add(table,item,p);continue
                c=re.match(r'\s*(enable|disable|force)\s+row\s+level\s+security\b',part,re.I)
                if c:add(table,{"kind":"row_security_declaration","mode":c[1].lower()},p);continue
                c=re.match(r'\s*alter\s+column\s+('+IDENT+r')\s+(set\s+not\s+null|drop\s+not\s+null|set\s+default|drop\s+default)\b',part,re.I)
                if c:add(table,{"kind":"alter_column","field":ident(c[1]),"operation":re.sub(r'\s+','_',c[2].lower())},p);continue
                if part.strip():gap("sql_alter_unresolved",p)
            return
        m=re.match(r'\s*create\s+(unique\s+)?index\s+(?:if\s+not\s+exists\s+)?'+IDENT+r'\s+on\s+('+TABLE+r')\s*\(',text,re.I)
        if m:
            end=closing(text,m.end()-1)
            cols=fields(text[m.end():end]) if end is not None else []
            if cols:add(ident(m[2]),{"kind":"unique_index" if m[1] else "index","fields":cols,
                                    "conditional":bool(re.search(r'\bwhere\b',text[end+1:],re.I))},m.start(2))
            else:gap("sql_index_unresolved",m.start(2))
            return
        m=re.match(r'\s*create\s+policy\s+'+IDENT+r'\s+on\s+('+TABLE+r')\b',text,re.I)
        if m:
            # Policies are potential authorization evidence, not a proof of active policy.
            add(ident(m[1]),{"kind":"row_policy_declaration"},m.start(1));return
        if re.match(r'\s*(create|alter|drop|do)\b',text,re.I):gap("sql_ddl_unresolved",0)

    def inventory(self):
        return [{"source_id":sid,"table":table,"declarations":rows,"deployed_schema":"unknown",
                 "migration_order":"unknown"} for (sid,table),rows in sorted(self.tables.items())]

    def match_reference(self,ref):
        name=ref.get("table")
        candidates=[(sid,table,rows) for (sid,table),rows in self.tables.items() if table.rsplit(".",1)[-1]==name]
        if len(candidates)!=1:
            return {"status":"ambiguous" if candidates else "unmatched","candidates":[{"source_id":x[0],"table":x[1]} for x in candidates]}
        sid,table,rows=candidates[0]
        return {"status":"candidate","schema":{"source_id":sid,"table":table,"declarations":rows,
                    "deployed_schema":"unknown","migration_order":"unknown"}}
    def match_request(self,request):
        # Pattern match alone can at most produce a candidate. The path must be
        # an observed, trusted actual request. Never associate an unrelated SQL
        # table just because its name matches a page label.
        if request.get("basis")!="trusted_event_initiator":return None
        return self._match_path(request,"rest_table_path_candidate")
    def match_session_response(self, response):
        if (response.get("association")!="session_only" or response.get("transport")!="bounded_https_relay"
                or response.get("outcome")!="upstream_response" or type(response.get("status")) is not int):
            return None
        return self._match_path(response,"session_response_rest_table_candidate")
    def _match_path(self,request,basis):
        m=re.fullmatch(r'/rest/v1/('+IDENT+r')/?',str(request.get("path") or ""))
        if not m:return None
        name=ident(m[1]);candidates=[row for row in self.inventory() if row["table"].rsplit(".",1)[-1]==name]
        if len(candidates)!=1:
            return {"status":"ambiguous" if candidates else "unmatched","basis":basis,
                    "candidates":[{"source_id":x["source_id"],"table":x["table"]} for x in candidates]}
        return {"status":"candidate","basis":basis,"schema":candidates[0],"execution":"unknown"}
