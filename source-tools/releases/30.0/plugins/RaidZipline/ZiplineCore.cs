using System.Numerics;
using System.Text.Json;
namespace RaidZipline;
public sealed record Rope(string Id, string Actor, double[] A, double[] B, string? BridgeState = null)
{
 public Vector3 Start => V(A);
 public Vector3 End => V(B);
 public Vector3 Delta => End-Start;
 public float Length => Delta.Length();
 public bool Vertical => MathF.Abs(Delta.Z) > new Vector2(Delta.X,Delta.Y).Length();
 static Vector3 V(double[] p) => new((float)p[0],(float)p[1],(float)p[2]);
 public float Closest(Vector3 p) => Math.Clamp(Vector3.Dot(p-Start,Delta)/Delta.LengthSquared(),0,1);
 public Vector3 At(float t) => Start+Delta*t;
 // Retained pure API for tests/consumers: all manual ride-direction input is disabled.
 public float Input(bool forward,bool back,bool left,bool right,float yaw)=>0;
 // Squared distance to a convex segment is convex along the body segment.
 // Bounded ternary minimization includes endpoints and handles parallel segments.
 public (float T,float Distance) BodyNear(Vector3 feet,Vector3 eye)
 {
  float low=0,high=1;
  (float T,float Distance) AtBody(float u){var body=Vector3.Lerp(feet,eye,u);float t=Closest(body);return(t,Vector3.Distance(body,At(t)));}
  for(int i=0;i<32;i++){
   float a=(2*low+high)/3,b=(low+2*high)/3;
   if(AtBody(a).Distance<=AtBody(b).Distance)high=b;else low=a;
  }
  return new[]{AtBody(0),AtBody(1),AtBody((low+high)/2)}.MinBy(x=>x.Distance);
 }
 public float AutoDirection(float t)=>t<=0.5f?1:-1;
 public static Vector3 GentleVelocity(Vector3 v)=>new(v.X,v.Y,MathF.Max(v.Z,-100));
 public float Advance(float t,float input,float speed,float dt) => Math.Clamp(t+input*speed*dt/Length,0,1);
 public static Rope[] Read(Stream stream)
 {
  var lines=JsonSerializer.Deserialize<Rope[]>(stream)??throw new InvalidDataException("Missing endpoints");
  if(lines.Length<11 || lines.Select(x=>x.Id).Distinct().Count()!=lines.Length ||
   lines.Any(x=>x.A.Length!=3||x.B.Length!=3||x.A.Concat(x.B).Any(v=>!double.IsFinite(v))||x.Length<1))
   throw new InvalidDataException("Invalid rope inventory");
  return lines;
 }
 public static Vector3 ReleaseVelocity(float yaw,float speed,float existingZ)
 {
  var xy=Push(0,yaw,speed); // impulse.Z is exactly zero, regardless of look pitch.
  return new(xy.X,xy.Y,existingZ);
 }
 public static Vector3 Push(float pitch,float yaw,float speed)
 {
  float p=pitch*MathF.PI/180,y=yaw*MathF.PI/180;
  return new(MathF.Cos(p)*MathF.Cos(y)*speed,MathF.Cos(p)*MathF.Sin(y)*speed,-MathF.Sin(p)*speed);
 }
}
