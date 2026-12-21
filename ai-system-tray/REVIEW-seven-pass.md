# Seven-pass review following 708be77

## 1. Layout and architecture
- Pre-existing · Tray.cs:13,62. The settings record and notification host share a file. Settings-only tests compile WPF dependencies too. Keep validation in Options and extract that record when adding a standalone test target.

## 2. Repetition and reuse
- Nit · Tray.cs:15,31,64. Defaults also define the provider allowlist. Adding a fourth provider without adjusting the length check rejects every saved order. Derive count from the same defaults.

## 3. Object design
- Nit · Tray.cs:15,32. Options now keeps defaults private and copies the provider array per instance. The same defaults check exact membership and length, so duplicates cannot displace a provider.

## 4. Overall quality
- Nit · Probe.cs:10. Validating settings also opens windows and writes example settings. Add a validation-only path for unattended tests. Release compilation succeeded without warnings.

## 5. Risk checks
- Pre-existing · Tray.cs:105,134 and Providers.cs:39. Shutdown can race a pending CLI read. Keep cancellation and post-await render guards from 708be77. The CLI uses direct hidden process launch. Added a settings-only probe that checks array isolation without showing windows or writing preferences. Probe passed.

## 6. Bugs and coverage
- Nit · README.md:19 and Probe.cs:10. The original probe overwrites debug preferences. Documented the non-writing mode and verified it passes. AITray.csproj:15 disables NuGet auditing. Run a separate advisory gate before distribution. No portable package built.

## 7. Hardening
- Pre-existing · Providers.cs:39 and Tray.cs:105. Test cancellation with fake slow providers before releasing. Then keep Probe.cs:10 in Windows CI to reject bad preferences. Release and probe builds passed with no errors or warnings. The settings-only probe passed. Live provider calls and a graphical exercise were outside this run.
