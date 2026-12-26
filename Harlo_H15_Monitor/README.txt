HARLO H15 MONITOR | BETA 0.32
Developed by Neolain
Independent, read-only Windows desktop monitor for the Harlo H15.

START HERE
==========
This program lets you see what your H15 is doing, record its performance over
time, and investigate problems or compare tuning configurations. It reads the
miner's local web API. It does not adjust your miner, control its fans, change
voltages, stop mining, install firmware, or send data to a cloud service.
You do not need to know programming or use a command prompt to run it.

1. INSTALL AND CONNECT
----------------------
Requirements: a Windows PC, Python 3.10 or newer with Tcl/Tk, and a Harlo H15
reachable over your local network. Windows 11 is the intended platform. No pip
packages are required. Other Windows versions may work but are not verified.

1) Extract the entire ZIP into a normal folder (right-click > Extract All).
   Keep all of its files together. Do not run directly from inside the ZIP.
2) If Python is not installed, get it from https://www.python.org/downloads/.
   Include Tcl/Tk and the Python launcher in the installation.
3) Double-click START_MONITOR.vbs to launch without a console window. If that
   fails, try START_MONITOR.pyw or START_MONITOR.bat. To create an optional
   desktop shortcut with the program icon, run CREATE_DESKTOP_SHORTCUT.vbs.
4) Find your H15's local IP address on its screen, router device list, or the
   address you use to open its web interface. Confirm that web interface opens
   from this PC. Enter that address in Miner IP (not the mining pool address).
   First launch displays "enter address" rather than an assumed IP.
5) Leave Poll (s) at 5 to start, then click Connect. When the button changes to Connected and Online appears,
   the readings should populate. During connection attempts it shows Connecting
   or Reconnecting; use Disconnect to stop automatic retries. "—" means a measurement is unavailable, not zero.
6) After the first successful connection, the program remembers the confirmed
   address. Auto-connect on launch is enabled by default. You can turn it off
   under Settings > Connection. An unsuccessful new address does not replace
   the last successful address. Missing/corrupt settings start without an IP.

If your miner requires an authorized API token, open Settings > Connection,
enter the token, save, and reconnect. It is optional, masked, and kept only in
memory. It is not saved to disk, so you may need to enter it after a restart.
Use this application on a trusted local network; HTTP is not encrypted.

2. WHAT EACH TAB DOES
---------------------
Live dashboard: Current BTC and LTC hashrates, total reported power, board and
VRM temperatures, cooling information, fan RPM/duty, voltage, uptime, shares
and error rates. Power reported by the miner is not a wall-meter reading.

History & graphs: Look back at recorded measurements. Choose a time range
and graph category. Move the mouse over a graph for exact recorded samples
and synchronized markers. Click legend entries to hide/show lines. Use the
history table to inspect samples and export CSV for analysis elsewhere.

ASIC chips: Individual chip measurements and diagnostic status. BTC chip
hashrate is shown in TH/s, LTC chip hashrate in MH/s. Board totals use TH/s for
BTC and GH/s for LTC. Toggle diagnostics for additional counters; click column
headings to sort. LTC individual-chip temperatures may not be available.
Diagnostic health bands are monitoring heuristics, not factory safety limits.

Pools & diagnostics: Active pool information reported by the mining engine,
share counters, network details, board state, recovery, communication errors,
reported tuning limits and other diagnostic information. Power rail state is
an observation based on telemetry, not proof that a regulator is switched off.
A zero hashrate does not necessarily mean a board has stopped consuming power.

Chip history & tuning: Select an individual chip and graph period. The upper
chart displays chip hashrate; the lower chart displays 1-, 5- and 60-minute
hardware error rates. Missing or unverifiable samples remain missing. Restart
recovery uses saved counter history where it can be verified. Amber shading
and markers identify observed startup/restart activity.

  Hover over either chart to see a floating, color-coded tooltip for the
  same timestamp, hashrate and all three hardware error rates. Both charts
  highlight the matching sample. The tooltip reflows into columns when the
  charts are short and remains visible during live refreshes.

  New in 0.28: The summary shows average/minimum/maximum hashrate, variation
  (coefficient of variation; smaller means more stable), average 5-minute HW
  error, available temperature statistics, peak errors, and percentage of
  recorded samples at/above configured thresholds. This is a sample fraction,
  not an exact percentage of elapsed time. Missing values are not treated as 0.
  Matched peers compares the selected chip against the same board and tuning
  settings at matching poll times. It shows coverage and best qualifying peer
  when available. It does not establish whether a chip is defective.

  Tuning history has its own time range (default 24 hours). Each row is a
  contiguous observed tuning period, not necessarily a unique configuration.
  Frequency/voltage/mode changes, counter/restart boundaries or missing data
  can separate periods. Start/end times are observations, not exact change
  times. The table has a fixed three visible rows by default. Scroll for more.
  It never expands or contracts based on the number of results. Use Collapse
  or Expand to change it manually; drag the divider between graphs to adjust
  their relative sizes. Settings > Graphs & layout controls these preferences.
  Select a row and click Show period (or double-click a cell) to view that
  period on the graphs; Live range returns to the normal rolling range.
  Set baseline and select another row to compare rates and HW percentage-point
  differences; Note stores an observation for that chip and period start in
  the local database. Notes are anchored to the observed start timestamp; a
  rolling date cutoff can change which start is displayed. Startup samples
  are excluded from tuning summaries by default, but retained in raw history.
  The latest 20,000 polls per query are available in chip history/tuning views;
  a long selected time range may not include every older poll. Full CSV export
  is not restricted to this view limit.

3. OTHER WINDOWS AND SETTINGS
-----------------------------
Firmware logs: The program automatically saves all firmware log messages it
successfully retrieves, even if this window is closed or the monitor is hidden
in the tray. This is independent of search and category filters. The viewer
shows the most recent 1,500 matching lines; Export filtered CSV includes all
matching archived lines. For all archived messages, select All and clear the
search before exporting. The miner can overwrite its own log buffer before a
poll retrieves it, so the archive is not guaranteed to contain every message.
Retrieval retries and counters, last success/attempt and error details are in
this window. The front page only reports main connection status.

Alerts: Review warnings triggered during this session. Click Settings to set
thresholds. Empty thresholds disable that individual warning. Startup HW alert
grace (default 180 seconds) suppresses individual chip HW alerts during known
miner startup only. Thermal, fan and hashrate alerts remain active. All samples
are still saved. Alerts are local notifications, not automatic miner protection.

Settings tabs:
  Connection       IP, optional API token, auto-connect.
  Units & formats  Celsius/Fahrenheit, uptime/time, best-share formatting.
  Table appearance Density, stripes, header lines, hover, diagnostic row colors,
                   saved widths and truncated-cell tooltips.
  Graphs & layout  Fixed tuning rows (1–5, default 3), default tuning period,
                   summary/peer display, startup exclusion, adjustable graph
                   divider and remembered chip panel layout.
  Alerts           Thresholds and startup grace.
  System tray      Minimize/close behavior.
  About            Version, developer and privacy information.
Apply saves changes without closing; Save saves and closes. Cancel discards
unapplied edits. Restore tab defaults resets only the selected tab's draft.
The last visited tab is remembered. Native tables use row-level diagnostic
colors and header-only dividers rather than individual cell grid lines.

Moving windows: In normal (restored) window mode, click and hold the left mouse
button over an unused background/frame area and drag. This works for the main
window and the program's Settings, Alerts, Firmware logs and warning windows.
Interactive controls, chart/legend areas, table cells/headers, text selection,
scrollbars and graph dividers keep their normal behavior. Native OS dialogs
and maximized/fullscreen windows retain normal window management behavior.

4. WHERE DATA IS SAVED
----------------------
The Open data folder button opens the shared local data directory:
  %LOCALAPPDATA%\Harlo_H15_Monitor\
  history.sqlite3  Recorded telemetry, ASIC samples, firmware archive and notes.
  settings.json    Preferences, addresses, thresholds and column widths.
  alerts.log       Local warning log, if created.
  startup_errors.log  Windowed launcher errors, if created.

The program records while running and connected, including while minimized
to the notification area if that option is enabled. Disconnect or Exit stops
recording. It is not a Windows service. Firmware logs are generally retrieved
every 20 seconds or the selected poll interval if longer; failures may delay
retrieval. Duplicate log lines are filtered. No automatic archive retention
limit is currently enforced. Monitor disk usage periodically.

5. HELPING TEST THE PROGRAM AND GATHERING DATA
---------------------------------------------
For a useful comparison on another H15:
1) Start with the miner's existing settings. Record the firmware version, BTC
   and LTC modes/frequencies/configured voltages, fan targets and room temp if
   known. Do not change tuning just to test the monitor.
2) Connect and leave the monitor running for at least an hour, preferably
   several hours. Longer monitoring is useful for 60-minute error windows.
3) Note any miner reboot, connection interruption or tuning change with its
   approximate time. The Add experiment note button records a note on a future
   sample; the chip tuning Note button attaches a note to the selected period.
4) Export the main history CSV and all-chip CSV using the relevant buttons.
   The pool CSV and firmware log CSV are useful for investigating anomalies.
   Include screenshots of relevant graphs/tables and the approximate time of
   the issue, plus the monitor version. Capture what happened, not just a final
   screenshot. Do not change the miner's safety settings for this test.
5) Report anything unexpected: missing measurements, odd rates, frozen or
   scrolling windows, connection/log retry errors, and what you did before
   the issue. If startup fails, use START_DIAGNOSTIC.bat to see the error.

PRIVACY: The local firmware archive is deliberately UNREDACTED. Exports,
settings and screenshots can include wallet addresses, worker/account names,
Wi-Fi names, IPs, serial numbers, MAC addresses or credentials if logged.
Review and remove private details from a COPY before sharing with anyone.
Do not share your whole data folder, settings.json, unreviewed database or
API token. Nothing is uploaded by this program. Sharing data is your choice.

6. UPDATING OR TROUBLESHOOTING
-----------------------------
Exit the previous version from its tray menu or close the window if close-to-
tray is disabled. Extract the new ZIP into a separate folder and launch it.
Existing settings and history are reused from the same local data directory.
For an extra precaution, close the program and copy the data directory before
upgrading. Keep the older program folder if you need to roll back. Newer note
records are in an additive table; existing sample data is not rewritten.

If the window does not launch, confirm Python/Tkinter is installed and all files
were extracted, then run START_DIAGNOSTIC.bat. If a second instance is already
running, open it from the tray or close it before launching again.
If connection fails, verify the miner web interface opens from this PC, check
its current IP and token if needed, and try Connect again. Missing readings
may mean the firmware does not expose that field. Firmware log retrieval errors
are separate from main telemetry connectivity. For intermittent log trouble,
open Firmware logs and record its Last request error and request counts.
If only one tuning row appears, the recorded configuration may simply have
remained unchanged in that period; use a longer tuning history period if data
exists. The table is intentionally compact and does not auto-resize.

Technical notes: monitoring is restricted to GET requests on the configured
miner (status, device status/info, pools and logs/history). There are no API
writes. Algorithm and per-chip rate types are tracked separately. Native and
calculated HW counts, pool rejects and communication counters are different
measurements. Graphs may contain real gaps. No missing data is invented.

VALIDATION
==========
106 offline regression checks passed under Linux/Xvfb, including connection
button states, reconnect handling, GUI layout, history and read-only API behavior. Existing nonfatal SQLite
resource warnings remain. Native Windows and physical H15 testing are pending.

VERSION HISTORY (NEWEST FIRST)
==============================
See CHANGELOG.txt for full details and FEATURES.txt for the feature inventory.
Beta 0.32  Themed chip-history horizontal scrollbar to match the program.
Beta 0.31  Adaptive chip chart hover tooltips and refresh persistence.
Beta 0.30  Connection button reflects confirmed connection and automatic retries.
Beta 0.29  Consistent dark checkbox styling, including hover and checked states.
Beta 0.28  Fixed tuning layout, chip comparison and notes, window dragging, beginner guide.
Beta 0.27  Tabbed settings and table appearance overhaul.
Beta 0.26  Independent mouse-wheel scrolling in each window.
Beta 0.25  Clean runtime-only release package.
Beta 0.24  Auto-connect, no log retry message on front page.
Beta 0.23  Address placeholder and token moved to Settings.
Beta 0.22  Improved log polling and diagnostics.
Beta 0.21  Unredacted firmware archive.
Beta 0.20  Firmware log archive, startup and recovery diagnostics.
Beta 0.19  Historical rolling error reconstruction.
Beta 0.18  Restore rolling error windows after monitor restart.
Beta 0.17  Algorithm-specific chip hashrate display units.
Beta 0.16  Clear graph legends and synchronized hover.
Beta 0.15  Individual chip health, tuning and history.
Beta 0.14  Extended pools and hardware diagnostics.
Beta 0.13  Abbreviated best-share display.
Beta 0.12  Single-instance protection.
Beta 0.11  Best-share history and tracking.
Beta 0.10  Graph styling and interactions.
Beta 0.09  Preferences, alerts, tray and history improvements.
Beta 0.08  Application icon and desktop shortcut.
Beta 0.07  ASIC table scrolling.
Beta 0.06  Adaptive startup sizing and dashboard scrolling.
Beta 0.05  Native title bar styling.
Beta 0.04  THOR-inspired dark theme.
Beta 0.03  Windowless launcher.
Beta 0.02  Synchronized graph hover.
Beta 0.01  Initial read-only monitor.
