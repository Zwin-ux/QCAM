/* Read the binary STL from each demo bundle. The renderer is shared with Create. */
function triangles(bytes) {
  const view = new DataView(bytes.buffer), count = view.getUint32(80,true);
  check(count>0 && count*50+84===bytes.length);
  const ids = new Map(), vertices = [], indices = new Uint16Array(count*3);
  for(let i=0; i<count; ++i) {
    for(let k=0;k<3;++k) {
      const start=96+50*i+12*k;
      const xyz=[0,4,8].map(j=>view.getFloat32(start+j,true));
      check(xyz.every(n=>Number.isFinite(n) && Math.abs(n)<=501));
      const key=xyz.join(",");
      if (!ids.has(key)) {
        check(ids.size<65535);
        ids.set(key,ids.size);
        vertices.push(...xyz);
      }
      indices[3*i+k]=ids.get(key);
    }
  }
  return {positions:new Float32Array(vertices),indices};
}
