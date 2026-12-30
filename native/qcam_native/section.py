"""Clip a single mesh in model space, keeping the original face owner per triangle."""
from dataclasses import replace


def clip(mesh, plane):
    axis, offset, direction = plane
    distance = [direction*(p[axis]-offset) for p in mesh.xyz]
    points, xyz = list(mesh.points), list(mesh.xyz)
    triangles, edges, owners = [], [], []
    crossings = {}

    def intersection(i, j):
        if not distance[i]:
            return i
        if not distance[j]:
            return j
        pair = min(i,j), max(i,j)
        if pair not in crossings:
            t = distance[i]/(distance[i]-distance[j])
            crossings[pair] = len(points)
            for values in (xyz,points):
                values.append(tuple(a+(b-a)*t for a,b in zip(values[i],values[j])))
        return crossings[pair]

    for face_index in range(len(mesh.triangles)//3):
        start = face_index*3
        tri = mesh.triangles[start:start+3]
        polygon, cut = [], []
        for i, j in zip(tri, tri[1:]+tri[:1]):
            if distance[i] <= 0:
                polygon.append(i)
            if (distance[i] <= 0) != (distance[j] <= 0):
                k = intersection(i,j)
                if k != i and k != j:
                    polygon.append(k)
                cut.append(k)
        if len(cut)==2 and cut[0]!=cut[1]:
            edges.extend(cut)
        for i in range(1,len(polygon)-1):
            triangles.extend((polygon[0],polygon[i],polygon[i+1]))
            owners.append(mesh.owners[face_index] if mesh.owners else -1)
    for k in range(0,len(mesh.edges),2):
        a,b=mesh.edges[k:k+2]
        if distance[a]>0 and distance[b]>0:
            continue
        if distance[a]>0:
            a=intersection(a,b)
        elif distance[b]>0:
            b=intersection(a,b)
        if a!=b:
            edges.extend((a,b))
    return replace(mesh, points=tuple(points), xyz=tuple(xyz), triangles=tuple(triangles),
                   edges=tuple(edges), owners=tuple(owners))
