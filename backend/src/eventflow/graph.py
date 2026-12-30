"""A small, deterministic and bounded workflow DSL. No arbitrary code or URLs."""
from __future__ import annotations
import json
import re
from typing import Literal, Any
from pydantic import BaseModel, Field, ConfigDict, model_validator
from eventflow.config import settings

NodeType = Literal["trigger", "transform", "condition", "delay", "log", "fail", "finish"]
NODE_ID = r"^[A-Za-z0-9_-]{1,64}$"
PATH = re.compile(r"^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){0,11}$")
MISSING = object()

class Node(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=NODE_ID)
    type: NodeType
    name: str = Field(min_length=1, max_length=100)
    config: dict[str, Any] = Field(default_factory=dict)
    x: float = Field(default=0, ge=-10000, le=10000, allow_inf_nan=False)
    y: float = Field(default=0, ge=-10000, le=10000, allow_inf_nan=False)

class Edge(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(pattern=NODE_ID)
    target: str = Field(pattern=NODE_ID)
    branch: Literal["next", "true", "false"] = "next"

class Graph(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nodes: list[Node] = Field(min_length=2, max_length=30)
    edges: list[Edge] = Field(max_length=60)

    @model_validator(mode="after")
    def validate_graph(self):
        ids = {n.id: n for n in self.nodes}
        if len(ids) != len(self.nodes):
            raise ValueError("Duplicate node ID")
        triggers = [n for n in self.nodes if n.type == "trigger"]
        if len(triggers) != 1:
            raise ValueError("Exactly one trigger is required")
        outbound: dict[str, dict[str,str]] = {i:{} for i in ids}
        inbound = {i:0 for i in ids}
        for e in self.edges:
            if e.source not in ids or e.target not in ids:
                raise ValueError("Edge refers to an unknown node")
            if e.branch in outbound[e.source]:
                raise ValueError("A node cannot have duplicate output branches")
            outbound[e.source][e.branch] = e.target
            inbound[e.target] += 1
        if inbound[triggers[0].id]:
            raise ValueError("Trigger cannot have incoming edges")
        for n in self.nodes:
            expected = {"true","false"} if n.type == "condition" else set() if n.type == "finish" else {"next"}
            if set(outbound[n.id]) != expected:
                raise ValueError(f"{n.name}: expected outputs {', '.join(sorted(expected)) or 'none'}")
            validate_config(n)
        visiting, seen = set(), set()
        def visit(i):
            if i in visiting: raise ValueError("Workflow contains a cycle")
            if i in seen: return
            visiting.add(i)
            for target in outbound[i].values(): visit(target)
            visiting.remove(i); seen.add(i)
        visit(triggers[0].id)
        if len(seen) != len(ids):
            raise ValueError("Every node must be reachable from the trigger")
        if not any(n.type == "finish" for n in self.nodes):
            raise ValueError("Workflow needs a finish node")
        if len(json.dumps(self.model_dump(),allow_nan=False).encode()) > settings().max_graph_bytes:
            raise ValueError("Workflow graph is too large")
        return self

def valid_path(value):
    return isinstance(value,str) and bool(PATH.fullmatch(value)) and len(value)<=200

def validate_config(n):
    c=n.config
    allowed={"trigger":set(),"transform":{"fields"},"condition":{"path","operator","value"},"delay":{"seconds"},"log":{"message"},"fail":{"until_attempt"},"finish":set()}[n.type]
    if set(c)-allowed: raise ValueError(f"{n.name}: unsupported configuration fields")
    if n.type=="transform":
        fs=c.get("fields",{})
        if not isinstance(fs,dict) or len(fs)>20: raise ValueError("Transform fields must be an object with at most 20 keys")
        for k,v in fs.items():
            if not isinstance(k,str) or len(k)>100: raise ValueError("Invalid field name")
            if isinstance(v,dict) and set(v)=={"$path"} and not valid_path(v["$path"]): raise ValueError("Invalid transform path")
    if n.type=="condition":
        if not valid_path(c.get("path")) or c.get("operator") not in {"eq","ne","exists","gt","gte","lt","lte","contains"}: raise ValueError("Invalid condition")
    if n.type=="delay" and (type(c.get("seconds")) is not int or not 1<=c["seconds"]<=3600): raise ValueError("Delay must be 1–3600 seconds")
    if n.type=="log" and (not isinstance(c.get("message",""),str) or len(c.get("message",""))>300): raise ValueError("Log message too long")
    if n.type=="fail" and (type(c.get("until_attempt")) is not int or not 1<=c["until_attempt"]<=5): raise ValueError("Failure demo attempts must be 1–5")

def path_get(data, path):
    for key in path.split("."):
        if not isinstance(data,dict) or key not in data: return MISSING
        data=data[key]
    return data

def condition(data, c):
    a=path_get(data,c["path"]); b=c.get("value"); op=c["operator"]
    if op=="exists": return a is not MISSING
    if a is MISSING: return False
    if op=="eq": return a==b
    if op=="ne": return a!=b
    if op=="contains": return isinstance(a,(str,list,dict)) and isinstance(b,(str,int,float,bool)) and b in a if not isinstance(a,str) else isinstance(b,str) and b in a
    if type(a) not in (int,float) or type(b) not in (int,float): return False
    return {"gt":lambda:a>b,"gte":lambda:a>=b,"lt":lambda:a<b,"lte":lambda:a<=b}[op]()

class StepFailure(Exception): pass

def evaluate_node(node: dict, data: dict, attempt: int):
    """Return (output, branch, delay seconds, message)."""
    typ=node["type"]; c=node["config"]; result=dict(data); branch="next"; delay=0; message="Step completed"
    if typ=="transform":
        for key,value in c.get("fields",{}).items():
            if isinstance(value,dict) and set(value)=={"$path"}:
                v=path_get(data,value["$path"])
                if v is MISSING: raise StepFailure("Transform source field is missing")
                result[key]=v
            else: result[key]=value
    elif typ=="condition":
        branch="true" if condition(data,c) else "false"; message=f"Condition evaluated to {branch}"
    elif typ=="delay":
        delay=c["seconds"]; message=f"Next step scheduled in {delay}s"
    elif typ=="log":
        message=c.get("message") or "Recorded checkpoint"
    elif typ=="fail":
        if attempt<c["until_attempt"]: raise StepFailure("Simulated transient failure")
        message="Simulated failure recovered"
    elif typ=="finish": branch="finish"; message="Workflow completed"
    if len(json.dumps(result,allow_nan=False).encode())>settings().max_event_bytes: raise StepFailure("Workflow output exceeds configured size limit")
    return result,branch,delay,message

def template_graph():
    return {
        "nodes":[
            {"id":"trigger","type":"trigger","name":"Incoming event","x":80,"y":100,"config":{}},
            {"id":"map","type":"transform","name":"Normalize order","x":360,"y":100,"config":{"fields":{"received":True,"customer":{"$path":"customer"}}}},
            {"id":"check","type":"condition","name":"High-value order?","x":640,"y":100,"config":{"path":"total","operator":"gte","value":100}},
            {"id":"priority","type":"transform","name":"Priority route","x":920,"y":40,"config":{"fields":{"route":"priority"}}},
            {"id":"standard","type":"transform","name":"Standard route","x":920,"y":200,"config":{"fields":{"route":"standard"}}},
            {"id":"finish","type":"finish","name":"Complete","x":1200,"y":100,"config":{}},
        ],
        "edges":[{"source":"trigger","target":"map","branch":"next"},{"source":"map","target":"check","branch":"next"},{"source":"check","target":"priority","branch":"true"},{"source":"check","target":"standard","branch":"false"},{"source":"priority","target":"finish","branch":"next"},{"source":"standard","target":"finish","branch":"next"}]
    }
