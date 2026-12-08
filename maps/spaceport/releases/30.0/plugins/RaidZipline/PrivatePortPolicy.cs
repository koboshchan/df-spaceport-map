namespace RaidZipline;
public enum PortDecision { Wait, Ready, Reject }
public static class PrivatePortPolicy
{
 public static bool MapAllowed(string map)=>map is "df_spaceport_v261" or "df_spaceport_v262" or "df_spaceport_v263" or "df_spaceport_v264" or "df_spaceport_v266" or "df_spaceport_v268_twopart" or "df_spaceport_v269_twopart" or "df_spaceport_v270_twopart_axis" or "df_spaceport_release27_0" or "df_spaceport_release28_0" || ((map.StartsWith("df_spaceport_release", StringComparison.OrdinalIgnoreCase) || map.StartsWith("kobosh_dfcs_spaceport", StringComparison.OrdinalIgnoreCase)) && !map.Contains("_part") && !map.EndsWith(".vpk"));
 public const int MaxAttempts=60;
 public static bool IsPrivateLaunch(string commandLine)
 {
  var args=commandLine.Split('\0',StringSplitOptions.RemoveEmptyEntries);
  // Reject ambiguous duplicate ports, alternate port switches and missing dedicated identity.
  var ports=args.Select((value,index)=>(value,index)).Where(x=>x.value=="-port").ToArray();
  return args.Contains("-dedicated") && ports.Length==1 &&
   ports[0].index+1<args.Length && args[ports[0].index+1]=="27016" &&
   !args.Any(x=>x.StartsWith("-port=")||x.StartsWith("+hostport"));
 }
 public static PortDecision Evaluate(bool privateLaunch,int? hostPort,int attempt)
 {
  if(!privateLaunch)return PortDecision.Reject;
  if(hostPort==27016)return PortDecision.Ready;
  // 27015 is the transient cold-start ConVar default, never authority to enable.
  // Exact -dedicated/-port 27016 launch is still mandatory; wait boundedly
  // for runtime 27016 before installing any gameplay callbacks.
  if(hostPort is not null && hostPort!=0 && hostPort!=27015)return PortDecision.Reject;
  return attempt>=MaxAttempts?PortDecision.Reject:PortDecision.Wait;
 }
}
