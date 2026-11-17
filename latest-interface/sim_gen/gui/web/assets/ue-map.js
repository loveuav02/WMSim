/* The original Amap tiles use GCJ-02. Keep application coordinates in WGS84
   and apply the offset only in the display projection, in both directions. */
function wgs84ToGcj02(ll){
  const lon=ll.lng, lat=ll.lat;
  if(lon<72.004 || lon>137.8347 || lat<0.8293 || lat>55.8271) return L.latLng(lat,lon);
  const pi=Math.PI, x=lon-105, y=lat-35;
  let dy=-100+2*x+3*y+0.2*y*y+0.1*x*y+0.2*Math.sqrt(Math.abs(x));
  dy+=(20*Math.sin(6*x*pi)+20*Math.sin(2*x*pi))*2/3;
  dy+=(20*Math.sin(y*pi)+40*Math.sin(y*pi/3))*2/3;
  dy+=(160*Math.sin(y*pi/12)+320*Math.sin(y*pi/30))*2/3;
  let dx=300+x+2*y+0.1*x*x+0.1*x*y+0.1*Math.sqrt(Math.abs(x));
  dx+=(20*Math.sin(6*x*pi)+20*Math.sin(2*x*pi))*2/3;
  dx+=(20*Math.sin(x*pi)+40*Math.sin(x*pi/3))*2/3;
  dx+=(150*Math.sin(x*pi/12)+300*Math.sin(x*pi/30))*2/3;
  const r=lat*pi/180, sin=Math.sin(r), magic=1-0.006693421622965943*sin*sin;
  dy=dy*180/((6378245*(1-0.006693421622965943))/(magic*Math.sqrt(magic))*pi);
  dx=dx*180/(6378245/Math.sqrt(magic)*Math.cos(r)*pi);
  return L.latLng(lat+dy,lon+dx);
}
function gcj02ToWgs84(ll){
  let guess=L.latLng(ll.lat,ll.lng);
  for(let i=0;i<8;i++){
    const p=wgs84ToGcj02(guess), dy=p.lat-ll.lat, dx=p.lng-ll.lng;
    guess=L.latLng(guess.lat-dy,guess.lng-dx);
    if(Math.max(Math.abs(dx),Math.abs(dy))<1e-10) break;
  }
  return guess;
}
function createRoadMapCRS(){
  const mercator=L.Projection.SphericalMercator;
  return L.extend({},L.CRS.EPSG3857,{
    projection:{
      bounds:mercator.bounds,
      project:ll=>mercator.project(wgs84ToGcj02(ll)),
      unproject:p=>gcj02ToWgs84(mercator.unproject(p))
    }
  });
}

/* Match the orthographic capture to the WGS84 local frame in simgen/geo.py.
   Image pixels represent east/north metres, rather than road-map coordinates. */
function createUeSceneCRS(meta){
  const c = meta.center || {};
  const lon0 = Number(c.longitude), lat0 = Number(c.latitude);
  const alt = Number(c.reference_altitude_m);
  const width = Number(meta.width_m), height = Number(meta.height_m);
  if(![lon0,lat0,alt,width,height].every(Number.isFinite) ||
     Math.abs(lon0)>180 || Math.abs(lat0)>=85 || width<=0 || height<=0 ||
     meta.projection!=='orthographic' || meta.north_up!==true){
    throw new Error('UE 俯视图缺少有效的地理信息');
  }
  const rad = Math.PI/180, a = 6378137, f = 1/298.257223563, e2 = f*(2-f);
  const slon = Math.sin(lon0*rad), clon = Math.cos(lon0*rad);
  const slat = Math.sin(lat0*rad), clat = Math.cos(lat0*rad);
  function ecef(lon,lat){
    const s = Math.sin(lat*rad), co = Math.cos(lat*rad);
    const n = a/Math.sqrt(1-e2*s*s);
    return [(n+alt)*co*Math.cos(lon*rad), (n+alt)*co*Math.sin(lon*rad), (n*(1-e2)+alt)*s];
  }
  const origin = ecef(lon0,lat0);
  const projection = {
    project(ll){
      const xyz = ecef(ll.lng,ll.lat).map((v,i)=>v-origin[i]);
      return L.point(-slon*xyz[0]+clon*xyz[1],
        -slat*clon*xyz[0]-slat*slon*xyz[1]+clat*xyz[2]);
    },
    unproject(p){
      // Intersect the east/north ray with the reference-altitude surface.
      // Iterating its up component also makes click/project round trips agree.
      let up = 0, lon = lon0*rad, lat = lat0*rad;
      for(let k=0;k<4;k++){
        const x = origin[0]-slon*p.x-slat*clon*p.y+clat*clon*up;
        const y = origin[1]+clon*p.x-slat*slon*p.y+clat*slon*up;
        const z = origin[2]+clat*p.y+slat*up;
        const r = Math.hypot(x,y);
        lon = Math.atan2(y,x);
        lat = Math.atan2(z,r*(1-e2));
        for(let j=0;j<8;j++){
          const s = Math.sin(lat), n = a/Math.sqrt(1-e2*s*s);
          lat = Math.atan2(z+e2*n*s,r);
        }
        const n = a/Math.sqrt(1-e2*Math.sin(lat)**2);
        up -= (r/Math.cos(lat)-n-alt)/Math.cos(lat-lat0*rad);
      }
      return L.latLng(lat/rad,lon/rad);
    }
  };
  const crs = L.extend({}, L.CRS.Earth, {
    projection,
    transformation: new L.Transformation(1,0,-1,0),
    scale: zoom => 256/width*2**zoom,
    zoom: scale => Math.log2(scale*width/256),
    infinite: true,
    wrapLng: undefined
  });
  return {crs, projection, width, height,
    bounds: L.latLngBounds(projection.unproject(L.point(-width/2,height/2)),
                          projection.unproject(L.point(width/2,-height/2)))};
}
