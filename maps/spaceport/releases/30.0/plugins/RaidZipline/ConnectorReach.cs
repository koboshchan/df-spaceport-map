using System.Numerics;
using System.Text.Json;
namespace RaidZipline;
// Pure OBB/AABB SAT, no CS2 APIs. Input is SHA-verified final packed-map MDAT bounds.
// Source matrix convention is row-major M * column vector, NOT System.Numerics row vectors.
public sealed class ConnectorBox {
 public string Id {get;}
 public string RopeId {get;}
 public Vector3 Center {get;}
 public Vector3[] Axes {get;}
 public double[] Half {get;}
 public ConnectorBox(string id,string ropeId,double[] min,double[] max,double[][] m){
  if(min.Length!=3||max.Length!=3||m.Length!=4||m.Any(r=>r.Length!=4)||
   min.Concat(max).Concat(m.SelectMany(r=>r)).Any(x=>!double.IsFinite(x))||
   Enumerable.Range(0,3).Any(i=>min[i]>=max[i])||
   m[3][0]!=0||m[3][1]!=0||m[3][2]!=0||m[3][3]!=1)throw new InvalidDataException("Invalid connector transform");
  Id=id;RopeId=ropeId;Axes=new Vector3[3];Half=new double[3];
  var mid=Enumerable.Range(0,3).Select(i=>(min[i]+max[i])/2).ToArray();
  Center=Transform(mid,m);
  for(int i=0;i<3;i++){
   var axis=new Vector3((float)m[0][i],(float)m[1][i],(float)m[2][i]);double length=axis.Length();
   if(length<1e-6)throw new InvalidDataException("Degenerate connector");
   Axes[i]=Vector3.Normalize(axis);
   Half[i]=(max[i]-min[i])/2*length+18; // Each OBB face moves 18 world units, scale-independent.
  }
  // Actual thirteen source matrices are orthogonal. Never silently approximate shear.
  if(Math.Abs(Vector3.Dot(Axes[0],Axes[1]))>1e-5||Math.Abs(Vector3.Dot(Axes[0],Axes[2]))>1e-5||
    Math.Abs(Vector3.Dot(Axes[1],Axes[2]))>1e-5)throw new InvalidDataException("Sheared connector unsupported");
 }
 public static Vector3 Transform(double[] p,double[][] m)=>new(
  (float)(m[0][0]*p[0]+m[0][1]*p[1]+m[0][2]*p[2]+m[0][3]),
  (float)(m[1][0]*p[0]+m[1][1]*p[1]+m[1][2]*p[2]+m[1][3]),
  (float)(m[2][0]*p[0]+m[2][1]*p[1]+m[2][2]*p[2]+m[2][3]));
 public bool Intersects(Vector3 min,Vector3 max){
  if(new[]{min.X,min.Y,min.Z,max.X,max.Y,max.Z}.Any(x=>!float.IsFinite(x))||min.X>max.X||min.Y>max.Y||min.Z>max.Z)return false;
  Vector3 center=(min+max)*.5f,half=(max-min)*.5f,delta=center-Center;
  Vector3[] world={Vector3.UnitX,Vector3.UnitY,Vector3.UnitZ};
  bool Separates(Vector3 a){
   if(a.LengthSquared()<1e-12)return false;
   double ra=Math.Abs(a.X)*half.X+Math.Abs(a.Y)*half.Y+Math.Abs(a.Z)*half.Z;
   double rb=Enumerable.Range(0,3).Sum(i=>Half[i]*Math.Abs(Vector3.Dot(a,Axes[i])));
   return Math.Abs(Vector3.Dot(delta,a))>ra+rb+1e-4; // Float world-coordinate rounding only.
  }
  foreach(var a in world.Concat(Axes))if(Separates(a))return false;
  foreach(var a in world)foreach(var b in Axes)if(Separates(Vector3.Cross(a,b)))return false;
  return true;
 }
}
public static class ConnectorReach {
 public static ConnectorBox[] Read(Stream stream,Rope[] ropes){
  using var doc=JsonDocument.Parse(stream);var root=doc.RootElement;
  if(root.GetProperty("map").GetString()!="df_spaceport_v266"||
   root.GetProperty("sourceSha256").GetString()!="a8f6a425a357050a8e77735ff4e07bd5a4f4deaceb57031c2c9cd0f83a084919")throw new InvalidDataException("Wrong map/proof");
  static double[] Array(JsonElement x)=>x.EnumerateArray().Select(v=>v.GetDouble()).ToArray();
  var result=new List<ConnectorBox>();
  foreach(var p in root.GetProperty("props").EnumerateArray()){
   var id=p.GetProperty("uuid").GetString()!;var rope=p.GetProperty("ropeId").GetString()!;
   if(!ropes.Any(r=>r.Id==rope)||result.Any(x=>x.Id==id))throw new InvalidDataException("Invalid rope/duplicate connector");
   var min=Array(p.GetProperty("min"));var max=Array(p.GetProperty("max"));
   var matrix=p.GetProperty("matrix").EnumerateArray().Select(Array).ToArray();
   var box=new ConnectorBox(id,rope,min,max,matrix);
   var corners=p.GetProperty("corners").EnumerateArray().Select(Array).ToArray();int n=0;
   foreach(double x in new[]{min[0],max[0]})foreach(double y in new[]{min[1],max[1]})foreach(double z in new[]{min[2],max[2]}){
    if(corners.Length!=8||Vector3.Distance(ConnectorBox.Transform(new[]{x,y,z},matrix),
       new Vector3((float)corners[n][0],(float)corners[n][1],(float)corners[n][2]))>.005)throw new InvalidDataException("Corner proof mismatch");
    n++;
   }
   result.Add(box);
  }
  if(result.Count!=13||result.Select(x=>x.RopeId).Distinct().Count()!=11)throw new InvalidDataException("Incomplete connector inventory");
  return result.ToArray();
 }
}
