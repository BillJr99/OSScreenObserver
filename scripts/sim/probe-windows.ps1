# sim-win lane: Windows desktop probe.
#
# Answers one question with evidence: does this runner have an interactive
# desktop where UI Automation and SendInput work? Prints one STEP line per
# check and writes screenshot.png, notepad-tree.txt, calc-tree.txt and
# probe-windows.txt. Every check is try/catch so a failure is evidence, not a
# crashed run. No product code is touched.

$ErrorActionPreference = "Continue"
$Out = "probe-windows.txt"

function Log([string]$m) {
    Write-Output $m
    Add-Content -Path $Out -Value $m
}

function Wait-Handle($proc) {
    for ($i = 0; $i -lt 40; $i++) {
        $proc.Refresh()
        if ($proc.MainWindowHandle -ne 0) { return $true }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

Log "=== Windows desktop probe $(Get-Date -Format o) ==="
Log "PS $($PSVersionTable.PSVersion) OS $([System.Environment]::OSVersion.VersionString)"

# --- session ---
try {
    $sid = (Get-Process -Id $PID).SessionId
    $sess = (query session 2>$null) -join "`n"
    Log "STEP session: OK id=$sid user=$env:USERNAME"
    Log "EVIDENCE query_session:`n$sess"
} catch {
    Log "STEP session: FAIL $($_.Exception.Message)"
}

# --- desktop size and screenshot ---
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    Log "STEP desktop_size: OK $($b.Width)x$($b.Height)"
    $bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
    $bmp.Save("$PWD/screenshot.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose()
    $bmp.Dispose()
    $bmp = New-Object System.Drawing.Bitmap("$PWD/screenshot.png")
    $nonblack = 0
    $total = 0
    for ($x = 0; $x -lt $bmp.Width; $x += 50) {
        for ($y = 0; $y -lt $bmp.Height; $y += 50) {
            $p = $bmp.GetPixel($x, $y)
            $total++
            if ($p.R -gt 16 -or $p.G -gt 16 -or $p.B -gt 16) { $nonblack++ }
        }
    }
    $bmp.Dispose()
    Log "STEP screenshot: OK nonblack=$nonblack/$total file=screenshot.png"
} catch {
    Log "STEP screenshot: FAIL $($_.Exception.Message)"
}

# --- UI Automation ---
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type -AssemblyName WindowsBase
    $root = [System.Windows.Automation.AutomationElement]::RootElement
    Log "STEP uia: OK root=$($root.Current.Name)"
} catch {
    Log "STEP uia: FAIL $($_.Exception.Message)"
}

# --- Notepad ---
$np = $null
try {
    $np = Start-Process notepad -PassThru
    [void](Wait-Handle $np)
    $np.Refresh()
    Log "STEP notepad_start: OK pid=$($np.Id) hwnd=$($np.MainWindowHandle) title=$($np.MainWindowTitle)"
} catch {
    Log "STEP notepad_start: FAIL $($_.Exception.Message)"
}

try {
    if ($np -and $np.MainWindowHandle -ne 0) {
        $el = [System.Windows.Automation.AutomationElement]::FromHandle($np.MainWindowHandle)
        $all = $el.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $lines = @()
        foreach ($e in $all) {
            $c = $e.Current
            $lines += "$($c.ControlType.ProgrammaticName)|$($c.Name)|$($c.AutomationId)"
        }
        Set-Content -Path notepad-tree.txt -Value $lines
        Log "STEP notepad_tree: OK elements=$($all.Count) file=notepad-tree.txt"
    } else {
        Log "STEP notepad_tree: SKIP no window"
    }
} catch {
    Log "STEP notepad_tree: FAIL $($_.Exception.Message)"
}

# --- SendInput ---
try {
    if (-not ("Native" -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class Native {
  [DllImport("user32.dll", SetLastError=true)] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll", SetLastError=true)] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);
  [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public InputUnion u; }
  [StructLayout(LayoutKind.Explicit)] public struct InputUnion {
    [FieldOffset(0)] public MOUSEINPUT mi;
    [FieldOffset(0)] public KEYBDINPUT ki;
    [FieldOffset(0)] public HARDWAREINPUT hi;
  }
  [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Sequential)] public struct HARDWAREINPUT { public uint uMsg; public ushort wParamL; public ushort wParamH; }
  public const uint INPUT_KEYBOARD = 1;
  public const uint KEYEVENTF_UNICODE = 0x0004;
  public const uint KEYEVENTF_KEYUP = 0x0002;
  public static void SendUnicode(string s) {
    var list = new System.Collections.Generic.List<INPUT>();
    foreach (char c in s) { list.Add(Key(c, false)); list.Add(Key(c, true)); }
    SendInput((uint)list.Count, list.ToArray(), Marshal.SizeOf(typeof(INPUT)));
  }
  static INPUT Key(char c, bool up) {
    INPUT i = new INPUT(); i.type = INPUT_KEYBOARD;
    i.u.ki.wVk = 0; i.u.ki.wScan = c; i.u.ki.time = 0; i.u.ki.dwExtraInfo = IntPtr.Zero;
    i.u.ki.dwFlags = KEYEVENTF_UNICODE | (up ? KEYEVENTF_KEYUP : 0);
    return i;
  }
}
'@
    }
    Log "STEP sendinput_lib: OK"
} catch {
    Log "STEP sendinput_lib: FAIL $($_.Exception.Message)"
}

try {
    if ($np -and $np.MainWindowHandle -ne 0) {
        [Native]::ShowWindow($np.MainWindowHandle, 9) | Out-Null
        [Native]::SetForegroundWindow($np.MainWindowHandle) | Out-Null
        Start-Sleep -Milliseconds 800
        [Native]::SendUnicode("Hello OSO")
        Start-Sleep -Milliseconds 800
        Log "STEP sendinput: OK sent=Hello OSO"
    } else {
        Log "STEP sendinput: SKIP no window"
    }
} catch {
    Log "STEP sendinput: FAIL $($_.Exception.Message)"
}

try {
    if ($np -and $np.MainWindowHandle -ne 0) {
        $el = [System.Windows.Automation.AutomationElement]::FromHandle($np.MainWindowHandle)
        $edit = $el.FindFirst([System.Windows.Automation.TreeScope]::Descendants,
            (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit)))
        $text = $null
        if ($edit -ne $null) {
            try { $vp = $edit.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern); $text = $vp.Current.Value } catch { }
            if (-not $text) { try { $tp = $edit.GetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern); $text = $tp.DocumentRange.GetText(-1) } catch { } }
        }
        Log "STEP notepad_readback: OK text=$text"
    } else {
        Log "STEP notepad_readback: SKIP no window"
    }
} catch {
    Log "STEP notepad_readback: FAIL $($_.Exception.Message)"
}

# --- Calculator ---
$calc = $null
try {
    $calc = Start-Process calc.exe -PassThru
    [void](Wait-Handle $calc 15)
    $calc.Refresh()
    Log "STEP calc_start: OK pid=$($calc.Id) hwnd=$($calc.MainWindowHandle) title=$($calc.MainWindowTitle)"
} catch {
    Log "STEP calc_start: FAIL $($_.Exception.Message)"
}

try {
    if ($calc -and $calc.MainWindowHandle -ne 0) {
        $el = [System.Windows.Automation.AutomationElement]::FromHandle($calc.MainWindowHandle)
        $all = $el.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
        $lines = @()
        foreach ($e in $all) {
            $c = $e.Current
            $lines += "$($c.ControlType.ProgrammaticName)|$($c.Name)|$($c.AutomationId)"
        }
        Set-Content -Path calc-tree.txt -Value $lines
        Log "STEP calc_tree: OK elements=$($all.Count) file=calc-tree.txt"
        foreach ($label in @("Four", "Plus", "Five", "Equals")) {
            $btn = $el.FindFirst([System.Windows.Automation.TreeScope]::Descendants,
                (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty, $label)))
            if ($btn -ne $null) {
                $ip = $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
                $ip.Invoke()
                Start-Sleep -Milliseconds 400
                Log "STEP calc_click: OK label=$label"
            } else {
                Log "STEP calc_click: FAIL label=$label not found"
            }
        }
        $res = $el.FindFirst([System.Windows.Automation.TreeScope]::Descendants,
            (New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::AutomationIdProperty, "CalculatorResults")))
        if ($res -ne $null) {
            Log "STEP calc_result: OK name=$($res.Current.Name)"
        } else {
            $names = ($all | ForEach-Object { $_.Current.Name } | Where-Object { $_ }) -join ","
            Log "STEP calc_result: FAIL CalculatorResults not found; names=$names"
        }
    } else {
        Log "STEP calc_tree: SKIP no window"
    }
} catch {
    Log "STEP calc_tree: FAIL $($_.Exception.Message)"
}

Get-Process notepad, calc -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Log "=== done ==="
