using System.Numerics;
namespace RaidZipline;
// Pure geometry. Exact finite-segment vs world AABB distance by piecewise-quadratic minimization.
// No samples/feet-origin approximation; tangency is inclusive. Input hull is actual native extents.
public static class RopeReach {
 public const double Reach=72;
 public static (float T,double Distance) Nearest(Rope rope,Vector3 min,Vector3 max){
  double[] lo={min.X,min.Y,min.Z},hi={max.X,max.Y,max.Z};
  double[] a={rope.Start.X,rope.Start.Y,rope.Start.Z},b={rope.End.X,rope.End.Y,rope.End.Z};
  if(lo.Concat(hi).Concat(a).Concat(b).Any(v=>!double.IsFinite(v))||Enumerable.Range(0,3).Any(i=>lo[i]>hi[i]))
   return(0,double.PositiveInfinity);
  double[] d=Enumerable.Range(0,3).Select(i=>b[i]-a[i]).ToArray();
  var cuts=new List<double>{0,1};
  for(int i=0;i<3;i++)if(d[i]!=0)foreach(double plane in new[]{lo[i],hi[i]}){
   double t=(plane-a[i])/d[i];if(t>0&&t<1)cuts.Add(t);
  }
  cuts=cuts.Distinct().Order().ToList();
  double best=double.PositiveInfinity,bestT=0;
  void Test(double t){
   double distance2=0;
   for(int i=0;i<3;i++){double p=a[i]+d[i]*t;double delta=p<lo[i]?p-lo[i]:p>hi[i]?p-hi[i]:0;distance2+=delta*delta;}
   if(distance2<best){best=distance2;bestT=t;}
  }
  foreach(var t in cuts)Test(t);
  for(int j=0;j<cuts.Count-1;j++){
   double left=cuts[j],right=cuts[j+1],mid=(left+right)/2,quadratic=0,linear=0;
   for(int i=0;i<3;i++){
    double p=a[i]+d[i]*mid;
    if(p>=lo[i]&&p<=hi[i])continue;
    double constant=a[i]-(p<lo[i]?lo[i]:hi[i]);
    quadratic+=d[i]*d[i];linear+=d[i]*constant;
   }
   if(quadratic>0)Test(Math.Clamp(-linear/quadratic,left,right));
  }
  return((float)bestT,Math.Sqrt(best));
 }
 public static bool Allowed(double distance)=>double.IsFinite(distance)&&distance<=Reach;
}
