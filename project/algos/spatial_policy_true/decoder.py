"""Deterministic legal-mask decoder; network logits never waive game rules."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

try:
    from .contract import (ADVISORY_PROPOSALS, BOARD, BUDGET_BINS,
                           INTENTS, MOBILE_UNITS, STATIONARY_OPS, in_bounds,
                           legal_mobile_count_bins, mobile_count_for_bin, own_spawn)
except ImportError:
    from contract import (ADVISORY_PROPOSALS, BOARD, BUDGET_BINS,
                          INTENTS, MOBILE_UNITS, STATIONARY_OPS, in_bounds,
                          legal_mobile_count_bins, mobile_count_for_bin, own_spawn)


def _top(logits: Sequence[float], legal: Sequence[int]):
    legal=[i for i in legal if 0<=i<len(logits)]
    return min(legal,key=lambda i:(-float(logits[i]),i)) if legal else None
def _xy(index): return (index%BOARD,index//BOARD)

@dataclass(frozen=True)
class Stationary: operation:str; xy:tuple[int,int]; shorthand:str|None
@dataclass(frozen=True)
class Mobile: shorthand:str; xy:tuple[int,int]; count:int
@dataclass(frozen=True)
class ActionPlan:
    intent:str; stationary:tuple[Stationary,...]; mobile:tuple[Mobile,...]; value:float
    @property
    def is_hold(self): return not self.stationary and not self.mobile
@dataclass(frozen=True)
class Proposal:
    name:str; score:float; xy:tuple[int,int]|None; unit:str|None; value:float; risk:float


class _Board:
    def __init__(self,state,config):
        self.state,self.config=state,config; self.sp=float(state.get_resource(state.SP,0)); self.mp=float(state.get_resource(state.MP,0)); self.units={}; self.blocked=set()
        self.names={};
        for u in config.get("unitInformation",[]):
            if isinstance(u,Mapping) and u.get("shorthand"): self.names[str(u["shorthand"])]=u
        ordered=list(self.names); self.wall,self.support,self.turret=(ordered+["FF","EF","DF"])[:3]; self.ping,self.emp,self.scrambler=(ordered+["PI","EI","SI"])[3:6]
        for xy in state.game_map:
            for unit in state.game_map[xy]:
                if bool(getattr(unit,"stationary",False)):
                    where=(int(xy[0]),int(xy[1])); self.blocked.add(where)
                    if int(getattr(unit,"player_index",1))==0: self.units[where]=unit
    def cost(self,short,upgrade=False):
        raw=dict(self.names.get(short,{})); raw.update(raw.get("upgrade",{}) if upgrade and isinstance(raw.get("upgrade"),Mapping) else {}); return max(0.,float(raw.get("cost1",0))),max(0.,float(raw.get("cost2",0)))
    def build_cells(self): return [(x,y) for y in range(14) for x in range(BOARD) if in_bounds(x,y) and (x,y) not in self.blocked]
    def spawn_cells(self): return [(x,y) for y in range(14) for x in range(BOARD) if own_spawn(x,y)]
    def upgrade_cells(self): return [xy for xy,u in self.units.items() if not bool(getattr(u,"upgraded",False))]
    def remove_cells(self): return list(self.units)
    def safe_after(self,added):
        # Terminal rejects structures that close every own route.  Test the
        # public board with a conservative diamond-grid BFS before emitting.
        blocked=set(self.blocked); blocked.add(added); frontier=[xy for xy in self.spawn_cells() if xy not in blocked]; seen=set(frontier)
        while frontier:
            x,y=frontier.pop()
            if y>=27: return True
            for nx,ny in ((x-1,y),(x+1,y),(x,y+1),(x,y-1)):
                if in_bounds(nx,ny) and (nx,ny) not in blocked and (nx,ny) not in seen: seen.add((nx,ny)); frontier.append((nx,ny))
        return False
    def can_build(self,short,cap): return bool(self.build_cells()) and self.cost(short)[0]<=min(self.sp,cap)
    def can_upgrade(self,cap): return any(self.cost(str(getattr(u,"unit_type","")),True)[0]<=min(self.sp,cap) for u in self.units.values())
    def can_remove(self): return bool(self.units)


class LegalDecoder:
    """A bounded action program with dynamic affordability/occupancy/path masks."""
    def __init__(self,config): self.config=config
    def _intent_legal(self,b,sp_cap,mp_cap):
        build=any(b.can_build(x,sp_cap) for x in (b.wall,b.support,b.turret)); upgrade=b.can_upgrade(sp_cap); remove=b.can_remove(); mobile=any(b.cost(x)[1]<=min(b.mp,mp_cap) for x in (b.ping,b.emp,b.scrambler)) and bool(b.spawn_cells())
        legal=[0]
        if build: legal.append(INTENTS.index("build"))
        if upgrade: legal.append(INTENTS.index("upgrade"))
        if remove: legal.append(INTENTS.index("remove"))
        if mobile: legal.append(INTENTS.index("attack"))
        if build or upgrade or remove or mobile: legal.append(INTENTS.index("mixed"))
        return sorted(set(legal))
    @staticmethod
    def _budget(logits,amount):
        choice=_top(logits,list(range(len(BUDGET_BINS)))); return max(0.,amount*BUDGET_BINS[choice or 0])
    def _stationary_options(self,b,intent,cap):
        allowed={"build":("wall","turret","support"),"upgrade":("upgrade",),"remove":("remove",),"mixed":("wall","turret","support","upgrade","remove")}.get(intent,())
        result=[]
        for op in allowed:
            if op in ("wall","turret","support") and b.can_build(getattr(b,op),cap): result.append(op)
            if op=="upgrade" and b.can_upgrade(cap): result.append(op)
            if op=="remove" and b.can_remove(): result.append(op)
        return result
    def decode(self,state,logits):
        b=_Board(state,self.config); sp_cap=self._budget(logits["sp_budget"],b.sp); mp_cap=self._budget(logits["mp_budget"],b.mp)
        intent_index=_top(logits["intent"],self._intent_legal(b,sp_cap,mp_cap)); intent=INTENTS[intent_index if intent_index is not None else 0]
        count_index=_top(logits["stationary_count"],list(range(len(logits["stationary_count"])))); requested=count_index or 0; stationary=[]; spent=0.
        for step in range(min(requested,len(logits["stationary_op"]))):
            options=self._stationary_options(b,intent,sp_cap-spent); opindex=_top(logits["stationary_op"][step],[STATIONARY_OPS.index(x) for x in options])
            if opindex is None: break
            operation=STATIONARY_OPS[opindex]; candidates=b.build_cells() if operation in ("wall","turret","support") else b.upgrade_cells() if operation=="upgrade" else b.remove_cells()
            legal=[y*BOARD+x for x,y in candidates if operation not in ("wall","turret","support") or b.safe_after((x,y))]
            cell=_top(logits["stationary_cell"][step],legal)
            if cell is None: break
            xy=_xy(cell); shorthand=getattr(b,operation) if operation in ("wall","turret","support") else None
            cost=b.cost(shorthand,False)[0] if shorthand else b.cost(str(getattr(b.units[xy],"unit_type","")),True)[0] if operation=="upgrade" else 0.
            if cost>min(b.sp,sp_cap-spent): break
            if operation=="remove": b.units.pop(xy,None); b.blocked.discard(xy)
            elif operation=="upgrade": setattr(b.units[xy],"upgraded",True)
            else: b.units[xy]=type("Planned",(),{"unit_type":shorthand,"upgraded":False})(); b.blocked.add(xy)
            b.sp-=cost; spent+=cost; stationary.append(Stationary(operation,xy,shorthand))
        mobile=[]; packet_index=_top(logits["mobile_packets"],list(range(len(logits["mobile_packets"])))); packets=packet_index or 0
        if intent in ("attack","mixed"):
            for packet in range(min(packets,len(logits["mobile_unit"]))):
                units=[i for i,s in enumerate((b.ping,b.emp,b.scrambler)) if b.cost(s)[1]>0 and b.cost(s)[1]<=min(b.mp,mp_cap)]
                unit_index=_top(logits["mobile_unit"][packet],units)
                cell=_top(logits["mobile_cell"][packet],[y*BOARD+x for x,y in b.spawn_cells()])
                if unit_index is None or cell is None: break
                short=(b.ping,b.emp,b.scrambler)[unit_index]; afford=int(min(b.mp,mp_cap)//b.cost(short)[1])
                # Every advertised logit has an exact cardinality range.  We
                # deliberately do not expose a guessed ``max_affordable``
                # class: replay packets do not prove ordered residual MP.
                count_index=_top(logits["mobile_count"][packet], legal_mobile_count_bins(afford))
                count=mobile_count_for_bin(count_index, afford) if count_index is not None else 0
                if count<1: break
                b.mp-=count*b.cost(short)[1]; mp_cap-=count*b.cost(short)[1]; mobile.append(Mobile(short,_xy(cell),count))
        return ActionPlan(intent,tuple(stationary),tuple(mobile),float(logits.get("value",0.)))
    @staticmethod
    def execute(state,plan,history=None):
        turn = int(getattr(state, "turn_number", -1))
        for action in plan.stationary:
            done=state.attempt_spawn(action.shorthand,list(action.xy),1) if action.operation in ("wall","turret","support") else state.attempt_upgrade(list(action.xy)) if action.operation=="upgrade" else state.attempt_remove(list(action.xy))
            if done and history and action.operation != "remove":
                history.own_placement(action.xy, shorthand=action.shorthand, operation=action.operation, turn=turn)
        for action in plan.mobile:
            done=state.attempt_spawn(action.shorthand,list(action.xy),action.count)
            if done and history:
                actual = action.count if isinstance(done, bool) else int(done) if isinstance(done, (int, float)) else action.count
                history.own_spawn(action.shorthand,action.xy,max(1, actual),turn=turn)


def advisory_proposals(logits):
    """Expose ranked support signals; this function never serializes commands."""
    choices=[]
    for i,name in enumerate(ADVISORY_PROPOSALS):
        xy=unit=None
        if name in ("build","upgrade","remove"):
            rank=logits["cell_rank"][0 if name == "build" else min(3,len(logits["cell_rank"])-1)]; pick=_top(rank,list(range(len(rank)))); xy=_xy(pick) if pick is not None else None
        if name == "attack":
            pick=_top(logits["mobile_unit"][0],list(range(len(logits["mobile_unit"][0])))); unit=MOBILE_UNITS[pick] if pick is not None else None
        choices.append(Proposal(name,float(logits["proposal"][i]),xy,unit,float(logits["value"]),float(logits["risk"])))
    return tuple(sorted(choices,key=lambda p:(-p.score,p.name)))
