MEDIAHOUSE — LOCAL WEBSITE DESIGN
26 November 2026

START HERE
Open dist/index.html in a normal web browser.
Open dist/design-plan.html for the complete site map and element inventory.
All links are relative. Keep the dist folder and assets together.
The supplied ZIP contains the same standalone files; extract it before opening.
No installation, build step or running application is required.

DELIVERABLES
40 screen templates + 2 anime title-state variants + 1 design-map page.
Shared styles.css with responsive desktop/mobile layouts.
One Default theme, defined in themes/default.json and applied across every page.
Appearance preview in Profile & playback; additional theme designs are deferred.
Full page and element inventory in HTML, plain text and JSON.
Local fictional artwork. No CDN, external image/font requests or JavaScript.
Review-only dialogs, native dropdowns, disclosures, form specimens and navigation.
Full-height screenshots and verification records in evidence/.

WHAT WORKS
Page links, native menus, dropdown selection, checkboxes and CSS preview dialogs.

WHAT IS ILLUSTRATED
Playback, search/filter/sort results, progress, downloads, account changes,
saved settings, pairing, integrations, health checks and all server mutations.
There is no app/API connection. No real credentials should be entered here.
CSS dialogs show layout; production focus management remains implementation work.
Sample titles share reusable detail templates, so several cards open the same specimen.

DESIGN DECISIONS
Dark charcoal with warm amber accents; shadcn-inspired native HTML/CSS patterns.
Default is the only theme. No light, alternate dark or system theme is included.
Shared colour tokens are separate from layout rules for later theme designs.
The anime title page has a large embedded player with episode and DUB selectors.
No episode-card grid on title pages.
Anime is a single catalogue with downloaded and not-downloaded titles together.
Downloaded badges mark local files; Watched badges remain after watched files are removed.
A separate Discover page is not part of this revision.
Sequential download review and receipts explicitly show predecessor waits.
Optional integrations are unconfigured; movie/TV acquisition stays unconfigured.
Personal account controls are separate from administrator account management.

FILES AND SCOPE
Everything for this task is contained in docs/design/website-prototype/.
plan.py holds the inventory; build_design.py generates the static pages.
Both are standalone design tooling and import no application code.
To regenerate after editing the design inventory, run:
  python docs/design/website-prototype/build_design.py
styles.css and assets/ are intentionally preserved by that generator.
themes/default.json is the editable theme definition. The generator produces
dist/theme-default.css; dist/theme-components.css binds shared components to it.
Do not edit generated theme-default.css directly. Change the JSON and regenerate.
Artwork/video overlays retain their contrast independently of page colours.
There is no theme-switching script or persisted production theme setting yet;
those come with the user's future theme designs and application implementation.

Optional temporary HTTP preview from the project root:
  python -m http.server 8768 --bind 127.0.0.1 --directory docs/design/website-prototype/dist
Then open http://127.0.0.1:8768/index.html and stop the server with Ctrl+C.
The in-app browser accepts HTTP(S); use a normal browser for direct local files.

APPLICATION GUARANTEE
The task changes only this design folder. No app implementation, configuration,
database, service, dependency, test, commit, push or deployment is performed.
Existing project files are compared against the pre-task SHA-256 baseline.

The plan distinguishes current backend foundations from planned streaming,
viewing progress, device-session and web-setup implementation. A working static
design is not evidence that those product features are already implemented.
