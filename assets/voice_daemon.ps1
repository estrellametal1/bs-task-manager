
param(
  [string]$WakeMode = "direct",
  [string]$ExtraApps = ""
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech

$culture = [System.Globalization.CultureInfo]::GetCultureInfo('en-US')
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture)
try {
  $rec.SetInputToDefaultAudioDevice()
} catch {
  Write-Output ('{"status":"ERROR","error":' + ($_.Exception.Message | ConvertTo-Json -Compress) + '}')
  exit 2
}

$coreCommands = @(
  "kill frozen apps", "kill all frozen applications", "close stuck programs", "terminate unresponsive windows",
  "kill not responding apps", "fix frozen apps", "end frozen tasks",
  "check for frozen apps", "scan for stuck windows", "are any apps frozen", "list hung applications",
  "clean memory", "free up ram", "clean background ram", "trim working sets", "optimize memory", "reclaim ram",
  "restart explorer", "restart windows explorer", "fix frozen taskbar", "reset taskbar",
  "diagnose pc", "status report", "whats slowing down my pc", "what is eating my ram", "what is using my gpu",
  "system health check", "bottleneck report", "give me a tactical sitrep",
  "go to performance", "open performance dashboard", "show performance",
  "show processes", "open processes tab", "sort processes by memory", "sort processes by cpu", "show top memory processes",
  "open cpu z", "open specs", "show hardware specifications", "show memory slots",
  "open sensors", "show thermals and sensors", "check temperatures",
  "open tuner", "go to tuner and fans", "open fan controller",
  "open lighting studio", "show lighting controls",
  "open work and agents", "open fabric view", "show science jobs",
  "open evidence", "open settings",
  "switch theme to forerunner", "halo forerunner mode", "set theme to hellforge", "use cyber metal theme",
  "change palette to cryo core", "switch to synthwave overdrive", "enable thermal sync theme",
  "set lighting to thermal overdrive", "make the rig crimson", "set rgb to gold", "make cpu block azure",
  "set gpu lights emerald", "change lighting effect to thrash pulse", "lighting load reactive", "dual tone lighting",
  "show all 32 logical cores", "show all logical processors", "switch cpu graph to overall", "all cores view",
  "collapse sidebar", "expand sidebar", "toggle navigation rail", "toggle 3d rig",
  "enable zero overhead mode", "turn off bench mode",
  "set fans to turbo", "fans full blast", "set motherboard fans regular",
  "export sensors to csv", "alert me if cpu temp hits 85", "set alert gpu above 80"
)

$appList = @("notepad", "chrome", "msedge", "edge", "discord", "steam", "spotify", "vlc", "blender", "code", "firefox", "calculator", "paint", "obs", "slack", "teams", "terminal", "python")
if ($ExtraApps) {
  foreach ($a in ($ExtraApps -split ',')) {
    $clean = $a.Trim().ToLowerInvariant()
    if ($clean -and ($appList -notcontains $clean)) { $appList += $clean }
  }
}

$dynCommands = New-Object System.Collections.Generic.List[string]
foreach ($c in $coreCommands) { $dynCommands.Add($c) }
foreach ($app in $appList) {
  $dynCommands.Add("close $app")
  $dynCommands.Add("kill $app")
  $dynCommands.Add("terminate $app")
  $dynCommands.Add("throttle $app")
  $dynCommands.Add("boost $app priority")
  $dynCommands.Add("filter processes by $app")
}

$cmdChoices = New-Object System.Speech.Recognition.Choices
$cmdChoices.Add($dynCommands.ToArray())

$wakes = New-Object System.Speech.Recognition.Choices
$wakes.Add(@("ancilla", "hey ancilla", "deus", "hey deus", "brain slayer"))

# Always load Wake + Command grammar
$gbWake = New-Object System.Speech.Recognition.GrammarBuilder
$gbWake.Culture = $culture
$gbWake.Append($wakes)
$gbWake.Append($cmdChoices)
$gWake = New-Object System.Speech.Recognition.Grammar($gbWake)
$gWake.Name = "WakeCommand"
$rec.LoadGrammar($gWake)

if ($WakeMode -ne "wake_only") {
  $gbDirect = New-Object System.Speech.Recognition.GrammarBuilder
  $gbDirect.Culture = $culture
  $gbDirect.Append($cmdChoices)
  $gDirect = New-Object System.Speech.Recognition.Grammar($gbDirect)
  $gDirect.Name = "DirectCommand"
  $rec.LoadGrammar($gDirect)
}

$rec.InitialSilenceTimeout = [TimeSpan]::Zero
$rec.BabbleTimeout = [TimeSpan]::Zero
$rec.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(320)

Write-Output ('{"status":"LISTENING","mode":' + ($WakeMode | ConvertTo-Json -Compress) + ',"phrases":' + $dynCommands.Count + '}')
[Console]::Out.Flush()

while ($true) {
  $res = $rec.Recognize([TimeSpan]::FromSeconds(4))
  if ($null -ne $res -and $res.Text) {
    $conf = [Math]::Round([double]$res.Confidence, 4)
    $gram = $res.Grammar.Name
    $minConf = if ($gram -eq "WakeCommand") { 0.48 } else { 0.62 }
    if ($conf -ge $minConf) {
      $payload = @{
        status = "RECOGNIZED"
        transcript = $res.Text
        confidence = $conf
        grammar = $gram
      } | ConvertTo-Json -Compress
      Write-Output $payload
      [Console]::Out.Flush()
    }
  }
}
