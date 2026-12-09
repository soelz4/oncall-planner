# On-call Planner Frontend

Responsive Persian frontend built with Next.js App Router and TypeScript.

Teams can submit numbered revisions during an open reporting period. Admin
exports include each team's latest approved version; earlier versions remain
available. History registration and Mattermost sending stay available independently
after either action and after reload. Both admin tabs filter by year and month;
history loads the selected month's metadata without downloading its files.
Team history displays the same total Excel/PDF archive saved by system admins,
with no deletion controls. Team admins can withdraw only pending requests; all
other request states are preserved. Only `/admin` offers total-history deletion.
Submissions close after day 15 of the reporting month, using Tehran time.

The Mattermost send button in `/admin` has a channel selector populated from the
backend configuration. The selector and send button share one border with a divider,
including on mobile. It defaults to `ims-on-call` and also offers `ims-team`.
Sent/resend status follows the selected channel and survives reload; switching
channels never sends automatically. The selector is disabled while sending or
when the reporting period is closed. No channel IDs or credentials are embedded
in the frontend, and no extra configuration request or polling loop is needed.

The header bell is visible to every signed-in user, including users with an empty
inbox. Notifications remain scoped by the backend, with an unread count and a
"mark all read" action. Notification links select the
relevant team, month and request. It refreshes every 30 seconds, on focus and
after successful request actions; notification failures remain inside the bell.
Hidden tabs pause polling unless browser notifications are enabled and allowed.

Browser alerts are optional: use **فعال‌سازی اعلان مرورگر** inside the bell.
Permission is requested only from that click, following the
[Notifications API guidance](https://developer.mozilla.org/en-US/docs/Web/API/Notifications_API/Using_the_Notifications_API).
Turning alerts off changes the app preference; it does not revoke the browser's
permission. Turning them on again reuses an existing Allow decision. Only the
user can reset that permission in browser site settings.
HTTPS (or localhost), Notifications API and service-worker support are required.
The worker only displays notifications and opens their links; it does not cache
pages or intercept API requests. New events and daily submission reminders are
deduplicated per user/browser across tabs; enabling does not replay old events.
Own actions stay in the inbox without an OS alert, and review details are kept
out of lock-screen previews. Users can turn browser alerts off from the bell.

An app tab must remain open for browser delivery, including in the background;
browser/OS suspension can delay alerts. Closed-app push delivery is not enabled.
Recent events remain available in the bell when the user returns. Unsupported or
blocked browser notifications do not affect the inbox or other app functions.
Both inbox reads and read acknowledgments pass through the frontend API proxy's
explicit `notifications` route.

## Development

Requires Node.js 24 and the backend running on port `8080`.

```bash
npm ci
npm run dev
```

Next.js proxies `/api` to `http://127.0.0.1:8080`. Set `BACKEND_URL` to override it.

## Verification

```bash
npm test
npm run typecheck
npm run build
```

## Docker Compose

Start the frontend from the repository root after setting up the backend and
shared network in the [setup guide](../README.md).

```sh
docker compose -f front/compose.yaml up --build -d --wait
```

The Vazirmatn font and robot favicon (`src/app/icon.png`) are bundled locally. The runtime does not require internet access.
The notification-center button uses a locally bundled
[Telegram SVG logo](https://commons.wikimedia.org/wiki/File:Telegram_logo.svg),
centered in its 44px circular control. [Logo usage](https://telegram.org/press#telegram-logos).
The main page initially shows the 16–15 reporting period containing today,
using Tehran time from the backend. Manual month navigation remains available.
Header controls stay in one row. Profile, notifications and theme use circular
44px buttons; navigation actions use rectangular buttons, with icon-only actions
on small screens and accessible labels retained. The planner, admin and report
pages share a profile menu showing the full name, email and role, with logout on
its own final row. It opens on hover, keyboard focus or tap, closes with Escape
or an outside click, and stays within the viewport. Theme preference is retained.
Dark mode combines midnight surfaces, violet accents, lavender focus rings and
a soft purple page glow. Calendar and status colors retain their meanings;
light mode keeps its existing palette. The theme uses shared CSS variables.

## Calendar zodiac artwork

The calendar heading shows the supplied animated zodiac figure for its
reporting month (the ending month of the default 16–15 period). Both supplied
GIF sets and their README are preserved in `public/zodiac/zodiac-animated/`,
alongside the original PNGs, constellation maps, previews, prompts, and source
notices. All assets are tracked in Git.

Only the selected month's transparent GIF is loaded, lazily, as the original
512 × 512, 120-frame file with its six-second loop. GIFs bypass the image
optimizer, stay byte-for-byte intact, and display below their intrinsic size.
The artwork sits directly on the plain calendar surface: no background effects, lines,
navy panel, borders, shadows, or CSS floating/rotation behind the GIF.
A separate borderless seasonal text area has a soft wash and fine SVG curves,
with a calendar title icon and a compact inline legend below. A static radial
mask gives the wash and curves a wider, continuous centre before fading to full
transparency at every edge, keeping
the text sharp. Decorative outlines are removed; day/status borders are unchanged.
The effects are confined to the text area and cannot extend into the neighbouring
artwork; on mobile they stay below the GIF. Day tooltips remain outside this clipping.

A static CSS wash sits behind the legend and calendar days only: blush/coral on
cream in light mode, blue/violet on slate in dark mode. It fades into the plain
header without extending behind the zodiac. No additional image downloads,
animation, or clipped tooltips are introduced; day/status colors remain unchanged.

Dark mode preserves the original star colors. Light mode uses a small native
[SVG color/alpha matrix](https://developer.mozilla.org/en-US/docs/Web/SVG/Reference/Element/feColorMatrix)
to turn dark-matted edges into soft transparency and render stars in contrasting
ink. Unlike brightness reduction, it retains the GIF's brightness-driven
shimmer without blur, extra downloads, or JavaScript frame processing.
A native `<picture>` selects the original full-resolution, lossless PNG for
reduced-motion preferences without downloading the GIF. This fallback also
bypasses resizing/recompression. Original assets are never modified.

The artwork is decorative and does not affect calendar data or day interactions.
No new dependencies, animation timers, or client-side media listeners are needed.

## Admin reports

System administrators can open **گزارش** beside Requests/History at
`/admin/report`. The page provides team/member totals, holiday counts, and an
interactive monthly line chart, with 3/6/12/24-month windows ending at the
latest saved reporting month. Filtering by team/member is immediate after one
compact API request; no chart library or additional runtime dependency is used.
Both report charts have a subtle CSS glow that travels along the existing lines
every 3.6 seconds. Nodes briefly brighten and expand as the pulse passes, timed
by distance along each line, including after resizing. Missing months remain
gaps; single points stay static. Both effects are disabled when reduced motion
is preferred; no animation timers are needed.
Only the latest saved schedule for each team/reporting month contributes.
Requests and drafts are excluded, and the backend enforces system-admin access.
Adding or deleting saved history updates the database used by reports and planning
history. Deleting a version removes data no remaining package uses; older saved
versions remain valid. Original requests are retained and their saved status is
refreshed. A shared refresh hook uses scoped database change versions returned by
the existing notification heartbeat; unchanged views do not fetch their data again.
Requests, history, reports, members, availability, shared drafts and holidays update
after local actions, across tabs, and within 30 seconds for other users while a tab
is visible and online. Returning to a tab or reconnecting also refreshes its data.
Deleted requests immediately retain their row with the deleted status. Background
updates keep filters, expanded timelines and scroll position, and defer replacing
unsaved plans or open member forms. Failed reads retry on the next heartbeat;
writes are never retried automatically. No WebSocket service or extra poller is used.

## Team reports

The **گزارش** button beside the main page's history/request buttons opens
`/teams/{team_id}/report` for the selected team. Every member can see their
own team's totals, monthly chart, and member breakdown, but not other teams.
The API enforces membership before reading data; `/admin/report` stays
system-admin-only. The report fixes the team scope instead of showing an
all-teams selector. System administrators can inspect any team.

Single-layer teams use one schedule; OS/DB include L1/L2 columns; Monitoring
includes separate morning/night columns and C&M/CBS/CRM/Internal group filters.
Member/group filtering is immediate without another request. Both report pages
reuse one responsive dashboard and native SVG chart, with no new dependencies.
Reports count only registered history; requests and saved drafts are excluded.

The calendar marks the signed-in person’s assigned days with a shining border
(deep teal in light mode, gold in dark mode) and a plain centered sparkle,
explained by **آنکال من** in its legend. It matches roster email and canonical
names for every role and displayed month, follows plan edits and existing
refresh events, and keeps holiday/today indicators visible. Today and future
cells keep their month/holiday colors, with a soft breathing border and brief
sparkle twinkle. Reduced motion uses a steady glow and sparkle. This uses the
already-loaded roster and plan without extra requests or timers.

Past calendar days use muted warm gray in light mode and slate gray in dark
mode, with a read-only label in the legend. The backend supplies `is_past` using
Tehran's date; the existing date-change heartbeat updates it without reloading.
Past cells retain keyboard/hover assignment details, while calendar editing and
right-click actions are disabled. Personal on-call markers stay visible with a
quiet, static appearance on past days. Today and future days remain active.

The sidebar includes team history, requests and member availability notes. A
note can be added with a selectable team member, separate Jalali year/month/day
fields and a description. Active notes are highlighted in purple above the
distribution notes and on matching calendar days.
Every team also has **درخواست آنکالی**, shown by a green `+` calendar marker
and a fourth tab under **سوابق و درخواست‌ها**. Calendar right-click opens either
day-request form with its date filled. On-call preference descriptions are optional;
Monitoring can choose morning, night, or either. Team admins can delete both request
types for their team; ordinary users can create/delete their own requests.
Every person, including requests entered by an admin, is limited to four distinct
days of each type per team and 16th-to-15th planning period. The form shows the
remaining allowance; deleting a request frees its day. Two Monitoring shifts on
one date count as one day for that type. Earlier days still count within the
period, and existing excess requests are preserved.
Preferences are applied by explicit auto-fill within quotas, coverage and rest
rules, with unmatched requests explained. Creating or deleting a request updates
the calendar/list immediately without changing the plan itself. Existing revision
refresh also reloads request permissions when team-admin membership changes.
Request revisions invalidate saved/cached explanations without losing draft edits.
Sending either a planner request or an Excel upload also saves the current
period on the backend atomically. The response acknowledges the saved draft;
request and draft refresh events update other tabs. New edits made during an
in-flight send remain unsaved and survive navigation/reload.
Monitoring's together/apart rules appear as gold information markers alongside
the assignment and availability icons in one calendar row. Hover shows both
people, the rule, selected shift and scope; full-period
rules appear every day. Keyboard focus combines that day's information in one
popup. Markers follow current edits immediately, and regular members can see
saved rules. This uses the existing draft data without extra API calls.

The admin History tab contains only the final merged Excel and total PDF package,
with one replaceable package per Jalali month.

The local administrator manages every team.
They see the complete planner for their own teams and can grant the same role
with the shield button in member management. Regular users see a read-only team
view and can open their team history, requests, and عدم آنکالي records; their
own عدم آنکالي request can be created from either the team calendar or that panel.

The main planner gives team administrators two mutually exclusive workflows:
build the schedule in the app with automatic/manual assignment, or upload a
completed team Excel template. Upload mode can download a clean template for
the selected team and period and attach the completed workbook directly to the
same request and history flow for manual review.

In planner mode, system and team admins can click a calendar day to assign its
on-call member, or both L1 and L2 members for a two-person team. The explicit
save button stores the monthly draft in PostgreSQL, so the same plan appears on
every device and is visible read-only to regular team users. Changing month
loads its saved draft without auto-filling; auto-fill runs only when its button
is pressed. The blue calendar marker shows assigned names on hover.

Auto-fill's exact distribution notes are saved alongside the plan in PostgreSQL;
team readers see the same notes without another scheduling request. Unsaved
manual or auto-filled work is kept in browser storage, isolated by authenticated
user, team and full period. A newer saved team draft takes precedence over an
older browser copy. Within the current tab, report navigation remembers the
selected team/month; a fresh tab, or a new current reporting period, starts at
today's default period. Browser storage is optional and never stores auth tokens.
Manual changes and incomplete plans have no distribution notes. Holiday changes
also invalidate notes; auto-fill generates a new explanation. Existing drafts
without a note snapshot remain note-free until auto-filled and saved again.

Monitoring uses one responsive schedule matrix with morning and night columns.
Each shift has two C&M selectors and one selector for CBS, CRM and Internal;
member management shows those four groups as tabs instead of L1/L2. Horizontal
day separators span the date, morning and night columns in both themes.
All manual/calendar Monitoring slots offer all scheduled Monitoring members,
with their home group shown in the option label. Auto-fill uses home groups.
Pair rules explicitly choose morning, night or both; legacy rules default to
both. Date and shift scope appear in calendar info and survive draft reloads.

Every team also has a برنامه‌ریزان tab for admins who do not work shifts.
An email is required; these people manage their own team and are excluded from
all scheduling choices. Existing admins who also work shifts stay in their
current groups. Member saves use canonical names returned by the backend, and
the shared config aliases also normalize older unsaved browser drafts.

## Monitoring editor

Only the Monitoring morning/night table has a fullscreen editor. It expands to
fill the viewport with the same live assignments, a Save button and an Exit
button. Enter/exit controls are icons with accessible labels and tooltips.
Expansion and collapse use a 220 ms View Transition, with a short fade fallback
for older browsers and immediate switching for reduced motion. The page position
and table scroll offsets are preserved. Escape closes it, focus stays inside while open, and closing preserves
edits and returns focus to the expand button. Ordinary team members retain
read-only access in either view. No additional library or browser permission
is required.

Monitoring's table includes saved arrangement settings: a history-fairness toggle
and repeatable together/apart pairs for the same shift, for one day or the full
period. Local drafts also retain these settings. Team admins can register
unavailability for morning, night or the whole day. Manual selections block
next-day work after a night, duplicate daily shifts and unavailable shifts; the
backend applies the same policies to drafts, submissions, exports and uploaded
Monitoring templates. Reporting table headers sort ascending/descending for all
teams, with numeric comparison and accessible sort state, without new requests.

System administrators can open `/notif` from the paper-plane icon in `/admin`.
It reuses the existing login and displays private Mattermost delivery status,
team filters and test sends. Its backend endpoints enforce system-admin access;
team administrators and regular users are denied. Private reminders run inside
the backend container. See the [backend README](../back/README.md) for
reminder configuration and operation.
