"""Pair policy and evidence for one fresh, illustrative translation. No execution data."""
from dataclasses import astuple
from hashlib import sha256
import json
from threading import Lock
from uuid import uuid4

from . import motion, motion_record, part, part_review, setup_project, simulation

GROUPS=("holder","spindle")
TARGETS=("fixture","part","stock","table")
PAIRS=tuple(group+"-"+target for target in TARGETS for group in GROUPS)
MEASUREMENTS=("status","component","fraction","evaluations","band_mm","volume","gap","lower_bound")
GAPS={
    "stock":"No actual starting stock is tied to this part.",
    "table":"The table has no registered position in this frame.",
    "work_offset":"No measured work offset binds the model to a machine.",
    "tool":"Cutter stickout and the installed tool assembly are unknown.",
    "enclosure":"There is no registered enclosure or machine envelope.",
    "program":"No verified program or producer record is linked to this part.",
    "machine":"A model reference does not identify the installed machine.",
    "path":"This single translation does not describe a machining path.",
}


def _require(value):
    if not value:
        raise ValueError("The translation, study or original inputs changed. Recompute the check.")


def _digest(value):
    return sha256(motion_record._encode(value)).hexdigest()


def _body(body):
    _require(type(body) is setup_project.Body and not body.assembly_v2 and "components" not in body.mesh)
    digest=sha256(body.raw).hexdigest()
    mesh=part._validate(body.mesh,digest)
    _require(part_review.index_part(mesh,"step:"+digest)==body.index)
    return dict(sha256=digest,geometry=body.index.geometry_digest,units=mesh["units"],
                bounds_mm=list(mesh["bounds"]),size_mm=list(mesh["size"]),volume_mm3=mesh["volume"])


def _evidence(primary,fixture,placement,study,index,spindle,axis,offset,request,data):
    try:
        _require(type(study) is simulation.Study and type(request) is bytes)
        motion_record.pack(primary,fixture,placement,study,index,spindle,axis,offset,request,data,
                           "holder-fixture")
        _require(simulation.simulate(primary,study.library)==study)
        tool=study.choices[index].disk
        spindle_info=None
        if spindle:
            indices=spindle.indices or ((1,2,3) if spindle.digest==motion.HTNC else (1,))
            spindle_info=dict(sha256=spindle.digest,archive=spindle.archive or None,
                              solids=list(indices),declared=bool(spindle.indices),
                              axis=spindle.axis or ("+Y" if spindle.digest==motion.HTNC else "+Z"),
                              datum_mm=list(spindle.datum) if spindle.indices else None)
        return dict(part=_body(primary),fixture=_body(fixture),placement_mm=list(placement),
                    source_frame="Part STEP coordinates",orientation="Fixed",axis=axis,
                    offsets_mm=list(offset),start_mm=list(data["start"]),end_mm=list(data["end"]),
                    tool=dict(library=study.library.sha256,index=index,guid=tool.guid,row=tool.row,
                              rows_digest=_digest(astuple(study.library)[2]),source_units=tool.unit,
                              segments_mm=[list(row) for row in tool.segments]),
                    spindle=spindle_info,missing=dict(GAPS))
    except (AttributeError,KeyError,TypeError,IndexError,ArithmeticError,RecursionError,
            part.PartError) as exc:
        raise ValueError("Cannot verify this translation.") from exc


class Review:
    """Keep original measurements and temporary exclusions separate from visual visibility."""

    def __init__(self,primary,fixture,placement,study,index,spindle,axis,offset,request,data):
        self._evidence=motion_record._encode(_evidence(
            primary,fixture,placement,study,index,spindle,axis,offset,request,data))
        self._response_id=_digest(data)
        self._request=request
        self._request_id=sha256(request).hexdigest()
        self._id=uuid4().hex
        self._lock=Lock()
        self._revision=0
        self._excluded={}
        self._observed={key:tuple(result[name] for name in MEASUREMENTS)
                        for key,result in data["results"].items()}

    def verify(self,primary,fixture,placement,study,index,spindle,axis,offset,request,data):
        self._require_current(request)
        evidence=_evidence(primary,fixture,placement,study,index,spindle,axis,offset,request,data)
        _require(self._evidence==motion_record._encode(evidence) and self._response_id==_digest(data))

    def _require_current(self,request):
        _require(type(request) is bytes and self._request==request)

    def _report(self):
        evidence=json.loads(self._evidence)
        pairs={}
        findings=[]
        counts={"checked":0,"missing":0,"excluded":0,"unassessed":0}
        for key in PAIRS:
            component,target=key.split("-")
            result=None
            if key in self._excluded:
                state,reason="excluded",self._excluded[key]
            elif key not in self._observed:
                why=[]
                if component=="spindle" and evidence["spindle"] is None:
                    why.append("No spindle group was supplied.")
                if target in ("stock","table"):
                    why.append(GAPS[target])
                state,reason="missing"," ".join(why)
            elif self._observed[key][0]=="unassessed":
                state,reason="unassessed","The solver could not finish this pair."
            else:
                state,reason="checked",None
                result=dict(zip(MEASUREMENTS,self._observed[key]))
                if result["status"]=="overlap":
                    findings.append(key)
            pairs[key]=dict(state=state,reason=reason,result=result)
            counts[state]+=1
        return dict(schema="qcam.translation-inspection/1",request_id=self._request_id,
                    session_id=self._id,revision=self._revision,registered=False,units="mm",
                    evidence=evidence,pairs=pairs,counts=counts,findings=findings,
                    skipped_intervals=None)

    def report(self,request):
        self._require_current(request)
        with self._lock:
            return self._report()

    def current(self,report,request):
        try:
            self._require_current(request)
            with self._lock:
                return _same(report,self._report())
        except (ValueError,TypeError,RecursionError,AttributeError):
            return False

    def edit(self,request,revision,pair,reason):
        """A nonempty reason excludes one checked pair. None restores it."""
        self._require_current(request)
        with self._lock:
            _require(type(revision) is int and revision==self._revision)
            if (type(pair) is not str or pair not in self._observed
                    or self._observed[pair][0]=="unassessed"):
                raise ValueError("Select a measured pair.")
            if reason is not None and (type(reason) is not str or not 1<=len(reason)<=240
                                       or reason!=reason.strip() or not reason.isprintable()):
                raise ValueError("Give a reason in 1–240 printable characters.")
            if reason!=self._excluded.get(pair):
                if reason is None:
                    self._excluded.pop(pair)
                else:
                    self._excluded[pair]=reason
                self._revision+=1
            return self._report()


def _same(value,expected):
    if type(value) is not type(expected):
        return False
    if type(expected) is dict:
        return len(value)==len(expected) and all(
            type(key) is str and key in expected and _same(item,expected[key])
            for key,item in value.items())
    if type(expected) is list:
        return len(value)==len(expected) and all(map(_same,value,expected))
    if type(expected) is float:
        return value.hex()==expected.hex()
    return value==expected
