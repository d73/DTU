# AI Tray review · 17 December 2026

Reviewed through 708be77 on Windows. Windows x64 Release and probe builds completed without errors or warnings. WPF sample probe passed. Live provider calls and portable redeployment were outside this verification.

## 1. Layout and architecture

- **Nit · AI Tray · Tray.cs:29,34.** Validation nested in file I/O required touching settings to test malformed values. Extracted Options.IsValid for the probe.

## 2. Repetition and reuse

- **Nit · AI Tray · Tray.cs:30 and Panel.xaml.cs:58.** Loading and editing could diverge on pixel limits. Continue sharing ValidSize. Probe covers invalid input.

## 3. Object-oriented design

- **Pre-existing · AI Tray · Tray.cs:65,135.** External code could reset Busy or Next mid-refresh and launch duplicate work. Restricted write access to Tray.

## 4. Overall quality

- **Nit · AI Tray · Probe.cs:11.** Preview screenshots alone miss malformed persisted colors. Added direct validation cases alongside the WPF probe.

## 5. Risk checks

- **Pre-existing · AI Tray · Tray.cs:32,137.** A terminal newline passed the old color pattern. A queued refresh could start after cancellation. Anchored colors to the actual end and checked cancellation before rendering. Fixed.

## 6. Bugs, legacy paths and coverage

- **Nit · AI Tray · AITray.csproj:18.** The normal build excludes Probe.cs. Compile it with StartupObject=Probe in a separate output directory so test settings never replace portable settings.

## 7. Prioritized hardening

- **Pre-existing · AI Tray · Tray.cs:29.** Run strict color checks in a Windows build job. A malformed color can otherwise reach the UI.
