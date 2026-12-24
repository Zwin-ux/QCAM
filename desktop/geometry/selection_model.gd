extends RefCounted
## Compose a local inspection sheet from measured capabilities. The model
## carries values and action IDs only. STEP strings never become callbacks.

static func matching(part:Dictionary,f:Dictionary) -> Array:
	# A dimension group helps navigate. It does not imply equal access.
	var group:=[]
	if not f.has("diameter") and not f.has("ends_xy"):
		return group
	for i in part.features.size():
		var other:Dictionary=part.features[i]
		if other.kind!=f.kind or absf(other.depth-f.depth)>0.00001:
			continue
		if f.has("diameter"):
			if absf(other.get("diameter",0)-f.diameter)>0.00001:
				continue
		elif absf(other.get("length",0)-f.length)>0.00001 or absf(other.get("width",0)-f.width)>0.00001:
			continue
		group.append(i)
	return group

static func compose(view,index:int) -> Dictionary:
	var facts:=[]
	var actions:=[]
	var group:=[]
	var part:Dictionary=view.part
	var item:Dictionary=part.faces[index] if view.surfaces else part.features[index]
	var m:={"facts":facts,"actions":actions,"group":group,"diagram":"none","description":"",
		"face":-1,"title":"","item":item}
	if view.surfaces:
		m.title="%s    Face %d"%[item.kind,index+1]
		m.description="Surface geometry"
		var b:Array=item.bounds
		facts.append(["Area",view.mm(item.area)+" mm²"])
		facts.append(["XYZ span",view.dims([b[3]-b[0],b[4]-b[1],b[5]-b[2]])+" mm"])
		if item.has("normal"):
			facts.append(["Normal",view.dims(item.normal,"   ")])
			m.diagram="projection"
			m.face=index
			actions.append(["normal","Face on"])
		if item.has("radius"):
			facts.append(["Radius",view.mm(item.radius)+" mm"])
		if view.lookup.has(index):
			actions.append(["parent","Open feature"])
		if actions.is_empty():
			actions.append(["detail","Focus surface"])
		return m

	m.title="%s %d"%[item.kind,view.number[index]]
	m.description="Feature dimensions"
	if item.has("diameter"):
		m.description="Axial section" if item.axis.size()==3 else "Partial cylinder"
		facts.append(["Diameter",view.short_size(item)+" mm"])
		if item.kind in ["Blind hole","Through hole"] and item.axis.size()==3:
			m.diagram="bore"
			if item.kind=="Through hole":
				actions.append(["reverse","Opposite end"])
			else:
				actions.append(["opening","View opening"])
	else:
		var profile:String=item.get("profile","")
		m.description="Floor projection"
		m.diagram="projection"
		m.face=int(item.faces[0])
		var width:="Length × width" if item.has("width") else "XY span"
		if profile=="circular":
			width="Outer diameter"
		facts.append([width,view.short_size(item)+" mm"])
		if item.has("ends_xy"):
			m.description="Straight slot"
			var a:Array=item.ends_xy[0]
			var b:Array=item.ends_xy[1]
			var span:=Vector2(a[0]-b[0],a[1]-b[1]).length()
			facts.append(["Centreline",view.mm(span)+" mm"])
			actions.append(["track","Centreline"])
		elif profile=="rounded_rectangle":
			facts.append(["Corner radius",view.mm(item.corner_radius)+" mm"])
	facts.append(["Wall span" if item.kind=="Bore segment" else "Depth",view.mm(item.depth)+" mm"])
	if item.has("islands"):
		var gap:Variant=item.get("gap")
		facts.append(["Islands",str(item.islands.size())])
		facts.append(["Floor area",view.mm(item.floor_area)+" mm²"])
		facts.append(["Floor gap","Unavailable" if gap==null else view.mm(gap.distance)+" mm"])
		if gap!=null:
			actions.append(["gap","View gap"])
	else:
		facts.append(["XYZ reference",view.dims(item.center,"   ")])
		if item.axis.size()==3:
			facts.append(["Axis",view.dims(item.axis,"   ")])
	var hit:Dictionary=view.obstruction(item)
	if not hit.is_empty():
		m.description="Access obstruction"
		actions.push_front(["obstruction","View block"])
	if actions.is_empty():
		actions.append(["floor","View floor"] if m.diagram=="projection" else ["detail","Focus wall"])
	if actions.size()<2 and item.kind!="Bore segment":
		group.append_array(matching(part,item))
		if group.size()>1:
			actions.append(["group","Show %d alike"%group.size()])
	if actions.size()<2 and item.kind=="Through hole":
		actions.append(["opening","View opening"])
	return m
