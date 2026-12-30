"""Occurrence paths are one-based and scoped to the embedded STEP and indexed geometry."""
from collections import Counter
from math import isclose

from .part import _check, _numbers


def key(node):
    return "occ:"+".".join(map(str,node["path"])) if node["path"] else "part"


def node_for(mesh,selection):
    for node in mesh.get("components",()):
        if key(node)==selection:
            return node
    return None


def at_face(mesh,face):
    return next(node for node in mesh["components"] if not node["children"]
                and node["first"] <= face < node["first"]+node["faces"])


def summary(nodes):
    leaves=[node for node in nodes if not node["children"]]
    return dict(instances=len(leaves), definitions=len({node["definition"] for node in leaves}),
                subassemblies=len(nodes)-len(leaves)-1, solids=nodes[0]["solids"])


def leaves(nodes, selected="part"):
    return {key(n) for n in nodes if not n["children"] and
            (selected=="part" or key(n)==selected or key(n).startswith(selected+"."))}


def name(node):
    return node["name"] or node["instance"] or f'Item {node["definition"]}'


def labels(nodes):
    total=Counter(node["definition"] for node in nodes)
    seen=Counter()
    for node in nodes:
        index=node["definition"]
        seen[index]+=1
        suffix=f"  ·  {seen[index]} of {total[index]}" if total[index]>1 else ""
        yield name(node)+suffix


def validate(mesh):
    nodes=mesh["components"]
    _check(type(nodes) is list and 1<len(nodes)<=256 and not mesh["features"])
    fields={"path","name","instance","definition","transform","children","first","faces","edge",
            "edges","volume","bounds","solids"}
    definitions={}
    i=0
    def visit(path,first,edge):
        nonlocal i
        _check(i<len(nodes) and len(path)<=12)
        node=nodes[i]
        i+=1
        _check(type(node) is dict and node.keys()==fields)
        _check(node["path"]==path and all(type(n) is int for n in node["path"]))
        for field in ("name","instance"):
            text=node[field]
            _check(type(text) is str and len(text)<=160 and text==text.strip()
                   and all(c.isprintable() and c not in "/\\" for c in text))
        for field in ("first","edge","children","faces","edges","definition","solids"):
            _check(type(node[field]) is int and node[field]>=0)
        _check(node["first"]==first and node["edge"]==edge and node["edges"]%2==0
               and node["faces"] and node["solids"] and 1<=node["definition"]<=len(nodes))
        signature=(node["name"],node["children"],node["solids"],node["faces"])
        _check(definitions.setdefault(node["definition"],signature)==signature)
        _numbers(node["bounds"],6)
        _numbers([node["volume"]],1)
        _check(node["volume"]>0)
        _numbers(node["transform"],12)
        rows=[node["transform"][j:j+3] for j in (0,4,8)]
        for row,a in enumerate(rows):
            for col,b in enumerate(rows):
                _check(isclose(sum(x*y for x,y in zip(a,b)),int(row==col),abs_tol=1e-7))
        if node["children"]:
            children=[]
            for number in range(1,node["children"]+1):
                child=visit(path+[number],first,edge)
                first+=child["faces"]
                edge+=child["edges"]
                children.append(child)
            _check(node["solids"]==sum(c["solids"] for c in children) and
                   isclose(node["volume"],sum(c["volume"] for c in children)) and
                   first==node["first"]+node["faces"] and edge==node["edge"]+node["edges"])
            boxes=[c["bounds"] for c in children]
        else:
            _check(node["solids"]<=128 and first+node["faces"]<=len(mesh["faces"]))
            boxes=[face["bounds"] for face in mesh["faces"][first:first+node["faces"]]]
        for axis,value in enumerate(node["bounds"]):
            _check(value==(min if axis<3 else max)(box[axis] for box in boxes))
        return node
    top=visit([],0,0)
    _check(i==len(nodes) and top["children"] and top["bounds"]==mesh["bounds"]
           and top["faces"]==len(mesh["faces"]) and top["edges"]==len(mesh["edges"])
           and top["volume"]==mesh["volume"])
