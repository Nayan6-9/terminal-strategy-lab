"""Vendored, standard-library portable forward for a spatial-true export.

It mirrors tools/ml_true/runtime.py's frozen 1x1 spatial graph.  The separate
copy lets a submitted algorithm run with only this directory and gamelib.
"""
from __future__ import annotations
import json
import math
from pathlib import Path
from typing import Any, Mapping

try:
    from .contract import ADVISORY_PROPOSALS, BOARD, BUDGET_BINS, COUNT_BINS, ContractError, EXPERTS, INTENTS, MOBILE_UNITS, PLANES, PORTABLE_FORMAT, SCALARS, STATIONARY_OPS, finite
except ImportError:
    from contract import ADVISORY_PROPOSALS, BOARD, BUDGET_BINS, COUNT_BINS, ContractError, EXPERTS, INTENTS, MOBILE_UNITS, PLANES, PORTABLE_FORMAT, SCALARS, STATIONARY_OPS, finite


def _silu(x):
    if x >= 0: return x / (1.0 + math.exp(-x))
    e = math.exp(x); return x * e / (1.0 + e)


class PortableNetwork:
    def __init__(self, artifact: Mapping[str, Any]) -> None:
        if artifact.get("format") != PORTABLE_FORMAT: raise ContractError("not a spatial-true portable export")
        self.variant = str(artifact.get("variant", "")); a = artifact.get("architecture", {})
        if self.variant not in ("standalone", "advisory") or not isinstance(a, Mapping) or (a.get("planes"), a.get("scalars"), a.get("board")) != (PLANES, SCALARS, BOARD): raise ContractError("incompatible portable architecture")
        if a.get("mobile_count_bins") != list(COUNT_BINS): raise ContractError("artifact predates categorical mobile-count semantics")
        self.c = int(a.get("channels", 0)); self.sh = int(a.get("scalar_hidden", 0)); self.h = int(a.get("state_hidden", 0)); self.steps = int(a.get("max_stationary_steps", 0)); self.packets = int(a.get("max_mobile_packets", 0))
        if min(self.c, self.sh, self.h, self.steps, self.packets) <= 0 or self.steps > 32 or self.packets > 4: raise ContractError("unsafe portable dimensions")
        self.t = {}
        for name, raw in (artifact.get("tensors") or {}).items():
            if not isinstance(raw, Mapping): raise ContractError("bad tensor")
            shape = tuple(int(x) for x in raw.get("shape", [])); data = raw.get("data", [])
            if not shape or len(data) != math.prod(shape): raise ContractError("tensor shape mismatch " + str(name))
            self.t[str(name)] = (shape, [finite(x, "tensor") for x in data])
        self._validate()

    @classmethod
    def load(cls, path: str | Path): return cls(json.loads(Path(path).read_text(encoding="utf-8")))
    def _get(self, name, shape):
        value = self.t.get(name)
        if value is None or value[0] != shape: raise ContractError("missing/invalid tensor " + name)
        return value[1]
    def _pair(self, name, out, inp): return self._get(name + ".weight", (out, inp)), self._get(name + ".bias", (out,))
    def _validate(self):
        self._get("shared.stem.weight", (self.c, PLANES, 1, 1)); self._get("shared.stem.bias", (self.c,)); self._pair("shared.scalar0", self.sh, SCALARS); self._pair("shared.scalar1", self.sh, self.sh); self._pair("shared.state", self.h, self.c + self.sh); self._pair("value", 1, self.h); self._pair("expert_gate", len(EXPERTS), self.h)
        named = (("intent",len(INTENTS)),("sp_budget",len(BUDGET_BINS)),("mp_budget",len(BUDGET_BINS)),("stationary_count",self.steps+1),("stationary_op",self.steps*len(STATIONARY_OPS)),("stationary_query",self.steps*self.c),("mobile_packets",self.packets+1),("mobile_unit",self.packets*len(MOBILE_UNITS)),("mobile_count",self.packets*len(COUNT_BINS)),("mobile_query",self.packets*self.c)) if self.variant == "standalone" else (("proposal",len(ADVISORY_PROPOSALS)),("cell_kind",len(STATIONARY_OPS)*self.c),("mobile_unit",self.packets*len(MOBILE_UNITS)),("mobile_query",self.packets*self.c),("risk",1),("mp_bank",1))
        for name, out in named: self._pair(name, out, self.h)
    @staticmethod
    def _lin(w, b, x): return [b[i] + sum(w[i*len(x)+j]*x[j] for j in range(len(x))) for i in range(len(b))]
    def _name(self, name, out, x): w,b=self._pair(name,out,len(x)); return self._lin(w,b,x)
    def _input(self, feature):
        tensor, scalars = feature.get("tensor"), feature.get("scalars")
        if not isinstance(tensor,list) or len(tensor)!=PLANES or not isinstance(scalars,list) or len(scalars)!=SCALARS: raise ContractError("feature shape differs")
        flat=[]
        for plane in tensor:
            if not isinstance(plane,list) or len(plane)!=BOARD: raise ContractError("feature plane differs")
            for row in plane:
                if not isinstance(row,list) or len(row)!=BOARD: raise ContractError("feature row differs")
                flat.extend(finite(v,"feature") for v in row)
        return flat,[finite(v,"scalar") for v in scalars]
    def _cells(self, spatial, queries, count):
        n=BOARD*BOARD; return [[sum(queries[q*self.c+k]*spatial[k*n+i] for k in range(self.c)) for i in range(n)] for q in range(count)]
    @staticmethod
    def _rows(v, rows, width): return [v[i*width:(i+1)*width] for i in range(rows)]
    def forward(self, feature):
        raw,scalars=self._input(feature); n=BOARD*BOARD; stem=self._get("shared.stem.weight",(self.c,PLANES,1,1)); bias=self._get("shared.stem.bias",(self.c,)); spatial=[0.0]*(self.c*n)
        for ch in range(self.c):
            for i in range(n): spatial[ch*n+i]=_silu(bias[ch]+sum(stem[ch*PLANES+p]*raw[p*n+i] for p in range(PLANES)))
        pooled=[sum(spatial[ch*n:(ch+1)*n])/n for ch in range(self.c)]; scalar=[_silu(v) for v in self._name("shared.scalar0",self.sh,scalars)]; scalar=[_silu(v) for v in self._name("shared.scalar1",self.sh,scalar)]; state=[_silu(v) for v in self._name("shared.state",self.h,pooled+scalar)]
        value=math.tanh(self._name("value",1,state)[0]); out={"variant":self.variant,"value":value,"opponent_value":-value,"expert_gate":self._name("expert_gate",len(EXPERTS),state)}
        if self.variant=="standalone":
            sq=self._name("stationary_query",self.steps*self.c,state); mq=self._name("mobile_query",self.packets*self.c,state)
            out.update({"intent":self._name("intent",len(INTENTS),state),"sp_budget":self._name("sp_budget",len(BUDGET_BINS),state),"mp_budget":self._name("mp_budget",len(BUDGET_BINS),state),"stationary_count":self._name("stationary_count",self.steps+1,state),"stationary_op":self._rows(self._name("stationary_op",self.steps*len(STATIONARY_OPS),state),self.steps,len(STATIONARY_OPS)),"stationary_cell":self._cells(spatial,sq,self.steps),"mobile_packets":self._name("mobile_packets",self.packets+1,state),"mobile_unit":self._rows(self._name("mobile_unit",self.packets*len(MOBILE_UNITS),state),self.packets,len(MOBILE_UNITS)),"mobile_count":self._rows(self._name("mobile_count",self.packets*len(COUNT_BINS),state),self.packets,len(COUNT_BINS)),"mobile_cell":self._cells(spatial,mq,self.packets)})
        else:
            cq=self._name("cell_kind",len(STATIONARY_OPS)*self.c,state); mq=self._name("mobile_query",self.packets*self.c,state)
            out.update({"proposal":self._name("proposal",len(ADVISORY_PROPOSALS),state),"cell_rank":self._cells(spatial,cq,len(STATIONARY_OPS)),"mobile_unit":self._rows(self._name("mobile_unit",self.packets*len(MOBILE_UNITS),state),self.packets,len(MOBILE_UNITS)),"mobile_cell":self._cells(spatial,mq,self.packets),"risk":self._name("risk",1,state)[0],"mp_bank":self._name("mp_bank",1,state)[0]})
        return out
