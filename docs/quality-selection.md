# Choosing quality per title: FHD vs UHD

Research report on giving the household a way to pick 1080p vs 4K for a movie, with the
industry/forum context behind it. Scope is the existing media stack (`radarr`/`radarr-uhd`,
`sonarr`/`sonarr-uhd`, `seerr`, `jellyfin`); nothing here has been applied to the manifests.

**Decision the report answers** (as clarified): the choice should happen **at play time**, and
**household members** must be able to make it — not the admin at request time, not a CLI call.

## TL;DR

| | |
|---|---|
| **Is your two-instance design wrong?** | No. It is the documented way to get both renditions of one title, because Radarr/Sonarr track **one file per movie/episode** ([Servarr wiki](https://wiki.servarr.com/radarr/installation/multiple-instances), [Umbrel Radarr note](https://apps.umbrel.com/app/radarr), [Radarr#2203 open since 2017](https://github.com/Radarr/Radarr/issues/2203)) |
| **What blocks play-time choice today?** | `movies/` and `movies-uhd/` are separate roots, so Jellyfin sees **two separate tiles**, not one item with two versions. Jellyfin versions require the files to be **in the same folder** with an exact filename prefix ([docs](https://jellyfin.org/docs/general/server/media/movies/)) |
| **Recommended fix** | A generated **merged library view** (`/data/media/library/…`) with clean `- FHD` / `- UHD` link names, both pointing at the existing files. Jellyfin scans only that. One tile, a version dropdown, household picks per playback |
| **Status** | `media-merge` is merged and **live** (enabled 2026-12-05 after a clean dry run). The remaining step is the manual Jellyfin repoint in §7 |
| **Label choice matters** | `2160p`-style labels force the highest resolution to be the **default** for every device. `FHD`/`UHD` labels (no digits) fall back to alphabetical order → **FHD default, UHD opt-in**, which is what you want while Jellyfin has no GPU transcoding enabled |
| **Cheapest immediate win** | Seerr UI only: tick `4K Server` + `Default 4K Server` on the `-uhd` instances and grant `Request 4K` → household gets **Request / Request in 4K** buttons. No manifests, works on v3.5.2 |
| **Do not do** | Point both instances at the same root folder. Radarr will fight over the folder and can delete the sibling tier ([r/radarr](https://www.reddit.com/r/radarr/comments/iog4uq/two_radarr_instances/), TRaSH: "you can not use the same root (media library) folder for both instances") |
| **Broken regardless of this decision** | One Bazarr for two Radarr instances (Bazarr refuses duplicates, [bazarr#404](https://github.com/morpheus65535/bazarr/issues/404)); `subgen`/`whisper` mount no media path or API keys at all; no `requests.storage` in the namespace quota so nothing bounds UHD growth |

## 1. Where "choose the quality" can live

There are three distinct decision points, and products only ever implement one or two of them:

| Point | Who does it | Requires |
|---|---|---|
| **Config-time** (a ranker always takes the best) | Radarr/Sonarr alone, Riven | nothing user-facing |
| **Request-time** ("grab *this one* in 4K") | Seerr/Overseerr, Ombi | both tiers reachable; the stack decides forever after |
| **Play-time** ("*this* viewing in 1080p") | Jellyfin/Plex/Emby versions, Stremio-style stream lists | **both files must already exist** |

Play-time is what you asked for, and it is the most demanding option: it needs two renditions on
disk (or a stream list from a debrid provider), a media server that collapses them into one item,
and clients that actually surface the picker.

## 2. What the industry and forums say

### 2.1 Commercial streaming: the user almost never picks

- **Netflix/Max/Disney+**: 4K is a **plan tier**, not a per-title choice. Per-profile "data usage"
  and per-title "4K UHD"/"Dolby Vision" **badges** are the whole UX ([reviews.com 4K matrix](https://www.reviews.com/entertainment/streaming/where-to-find-4k-content-in-2025), [Variety on Max dropping 4K from Standard](https://variety.com/2023/digital/news/maxs-standard-plan-dropping-4k-content-concurrent-streams-three-to-two-1235778362)).
- **Apple TV app**: quality is decided at **purchase** ("it automatically plays in the best quality
  format available for the device"), and old HD purchases were retroactively **upgraded to 4K**
  ([Apple support 119599](https://support.apple.com/en-ug/119599)).
- **YouTube TV / Fubo / Channels DVR / Plex**: the real user control is a **ceiling or a mode**
  (Auto / Higher quality / Data saver, "Original Quality"), enforced by transcoding — not a file
  chooser ([support.google.com](https://support.google.com/youtubetv/answer/10383365),
  [support.fubo.tv](https://support.fubo.tv/hc/en-us/articles/360018823391-How-do-I-change-the-Video-Quality-on-my-Fubo-app),
  [getchannels.com](https://getchannels.com/docs/apps/usage/settings)).
- **Sling and DIRECTV** do show "two assets labelled 4K" / a LIVE4K channel — because those are
  genuinely **different encodes/productions**, exactly your FHD-vs-UHD file situation
  ([sling.com/help/en/4k](https://www.sling.com/help/en/4k), [directv.com](https://www.directv.com/support/article/000093513)).
- **OTT platforms expose the mechanism as an API**: Mux `?max_resolution=2160p`
  ([docs](https://www.mux.com/docs/guides/control-playback-resolution)), Cloudflare Stream
  `?clientBandwidthHint=` ([docs](https://developers.cloudflare.com/stream/viewing-videos/using-own-player/)).
  Conceptual mapping: ABR ladder ≈ your two renditions; `max_resolution_tier` at ingest ≈ tier
  chosen at request; `?max_resolution` at play ≈ version dropdown.

**Takeaway worth copying:** *one item + quality as filterable metadata + a badge*, and a user choice
at the point where the system can actually honour it.

### 2.2 IPTV: quality tiers are groups and entitlements, never a picker

- There is **no standard for quality metadata in M3U** — `group-title="FHD"`/`"4K"` is a de-facto
  convention honoured by TiviMate/OTTNav/Kodi ([uniplayer m3u spec](https://uniplayer.net/docs/specs/m3u)).
  Xtream Codes has no quality axis at all in its data model; "4K packages" are **bouquets** assigned
  to the line ([XTream API docs](https://github.com/worldofiptvcom/xtream-codes-api-documentation/blob/master/XTREAM_CODES_API_DOCUMENTATION.md)).
- The correct client-side mechanism, HLS multivariant playlists (`EXT-X-STREAM-INF` with
  `BANDWIDTH`/`RESOLUTION`/`CODECS`, [RFC 8216](https://datatracker.ietf.org/doc/html/rfc8216)),
  is essentially **unused by IPTV** — an `index.m3u8` is a single rendition, so there is nothing to
  choose, and carrier IPTV is multicast TS with **no ABR at all**
  ([APNIC](https://blog.apnic.net/2022-06-03/how-does-iptv-work), [ITU-T J.484](https://www.itu.int/epublications/publication/itu-t-j-484-2023-11-requirements-of-multicast-adaptive-bitrate-m-abr-ip-delivery)).
- Home IPTV proxies are converging on **one item with ranked, probed alternates**, not N tiles:
  Threadfin's 3 backup channels + ffprobe panel ([src/m3u.go](https://github.com/Threadfin/Threadfin/blob/main/src/m3u.go)),
  Dispatcharr's ordered streams with **measured throughput** ranking
  ([docs](https://dispatcharr.github.io/Dispatcharr-Docs/channels/)),
  and iptv-org's best-only playlists with `quality` as a typed field ([docs](https://github.com/iptv-org/iptv/blob/master/docs/playlists.md)).
- **Labels lie.** RTVE has aired La 1 UHD as **1080p50 HLG upscaled to 2160p50**
  ([tmbroadcast](https://tmbroadcast.es/rtve-en-uhd), [manugf](https://manugf.com/la-1-uhd-ya-esta-emitiendo-en-tdt-por-el-rge2));
  UEFA downgraded Euro 2024 to 1080p HDR on purpose
  ([FlatpanelsHD](http://www.flatpanelshd.com/news.php?id=1714376727&subaction=showfull)).
  Forum consensus is FHD 50p HEVC at honest bitrate > fake UHD; the Spanish paid tier went the same
  way (LaLiga UHD replaced by LaLiga HDR, to user hostility — [ComputerHoy](https://computerhoy.20minutos.es/entretenimiento/cal-otra-arena-clientes-movistar-plus-pero-peor-calidad-1469494)).
- Spain's gating model is the clearest real-world template: **entitlement × device × codec**, with
  the UHD icon rendered *only on UHD-capable devices* ([Movistar](https://comunidad.movistar.es/kb/Movistartv/disfruta-de-los-contenidos-de-movistar-plus-con-calidad-dolby-yo-4k-en-tu-smart-/4797482)).

**Anti-patterns this exposes** (all apply to a naive FHD/UHD implementation): N library entries
differing only in bitrate; quality inferred from free text; a visible selector the transport can't
honour; resolution treated as the quality axis.

### 2.3 Servarr/Plex forums in 2026

- **Two instances are justified only for** (a) both tiers of the same title, (b) hard access control,
  (c) per-tier size limits that one profile can't express. Sonarr v5 moved size limits **into the
  quality profile**, removing excuse (c) on the TV side ([forums.sonarr.tv](https://forums.sonarr.tv/t/upgraded-from-v4-to-v5-quality-settings-cant-be-seen/41139)).
- The default advice is now **one instance, one library, one copy, let hardware tone-mapping serve
  the rest** — "the old 'never transcode 4K' rule is outdated" ([r/radarr](https://www.reddit.com/r/radarr/comments/1mr2iy3/why_do_people_have_two_instances_of_radarr/),
  [r/sonarr](https://www.reddit.com/r/sonarr/comments/1l9oa16/why_do_so_many_users_have_extra_instances_for_4k/)),
  with the counter-argument being access control ("4K for me, 1080p for everyone else").
- The **single-library-with-versions** pattern is the enthusiast standard for exactly your goal, and
  it is documented by all three servers ([Jellyfin](https://jellyfin.org/docs/general/server/media/movies/),
  [Plex](https://support.plex.tv/articles/200381043-multi-version-movies/),
  [Emby](https://emby.media/support/articles/Movie-Naming.html)). Plex's own warning: "You should
  not rely on a choice being presented" — **Jellyfin is the more reliable picker of the three**.
- Known cost of a **separate 4K library**: duplicate Continue Watching rows, search noise, and
  double maintenance. Widely read as obsolete except for entitlement control.

## 3. Options

### A. Play-time version picker on your existing files — **recommended**

One Jellyfin library pointed at a **merged view**: for each title that exists in both tiers, one
folder containing two links, named so Jellyfin groups them as versions.

```
/data/media/library/movies/Dune (2021) [imdbid-tt1145540]/
├── Dune (2021) [imdbid-tt1145540] - FHD.mkv   -> hardlink → /data/media/movies/…[Bluray-1080p]…mkv
└── Dune (2021) [imdbid-tt1145540] - UHD.mkv   -> hardlink → /data/media/movies-uhd/…[Bluray-2160p]…mkv
```

Why links and not a restructure: it keeps both *arr instances in their own roots (which the Servarr
wiki **requires** and which prevents Radarr deleting the sibling tier), needs no rename of ~TB of
media, and is **declarable** — the merge is a job whose inputs are the two Radarr/Sonarr APIs, so
`git revert` takes the library back.

Mechanism details that decide the design (verified against Jellyfin `master`/`v12.2` source and docs;
[Jellyfin docs](https://jellyfin.org/docs/general/server/media/movies/),
[independent source read](https://github.com/hyprsh/kestrel/blob/research/multi-version-naming/research/multi-version-naming.md)):

- Grouping is done **per folder** by `VideoListResolver.IsEligibleForMultiVersion`: same year, each
  filename starts with the folder name, and the remainder must be empty or start with `-`, `_`, `.`
  or be a *complete* `[...]` group. **If one file fails, the whole folder falls back to separate
  Movies.**
- Consequence: **TRaSH naming does not group.** `Movie (2021) [imdbid-x] [Bluray-2160p][x265]-GRP`
  has a remainder that starts with a bracket but continues past the first `]`, so it is not a
  complete group. Your current file names will never produce a version dropdown on their own.
- Default version = **first in the sorted list**. Files whose name matches `[0-9]{2}[0-9]+[ip]`
  sort first by resolution **descending**; the rest sort alphabetically. So `- 2160p`/`- 1080p`
  ⇒ 4K becomes everyone's default; `- FHD`/`- UHD` ⇒ **FHD is the default**, UHD is opt-in.
- There is **no API to pin the primary version** ([jellyfin#17664, open](https://github.com/jellyfin/jellyfin/issues/17664)),
  and **no per-device/per-user version preference** in any official Jellyfin client
  ([features.jellyfin.org#508](https://features.jellyfin.org/posts/508/smartly-handle-multiple-qualities-of-the-same-movie)).
  Naming is the only lever you get.
- Jellyfin 12 follows **symlinked media at play time rather than scan time**
  ([12.0 release post](https://jellyfin.org/posts/jellyfin-release-12.0/)), so hardlinks are the
  safer primitive here (same filesystem: `media-pvc` is one local-path volume at `/mnt/media`, so
  `movies/` ↔ `movies-uhd/` hardlink fine and cost **zero** extra space). Sidecars
  (`.srt`/`.ass`/`.nfo`/images) must be linked alongside, or Jellyfin won't find them next to the link.
- Episode versions work in 12.x ([PR#16239](https://github.com/jellyfin/jellyfin/pull/16239)), so
  `tv/` + `tv-uhd/` get the same treatment.

Client support for the resulting dropdown: **Jellyfin Web** ✅, **Jellyfin Android TV** ✅ (historically
buggy: [androidtv#1521](https://github.com/jellyfin/jellyfin-androidtv/issues/1521)),
**Kodi + jellyfin-kodi** ✅ (and a fork maps them to native Kodi video versions),
**Swiftfin** ✅ (multi-version in the tvOS rewrite), **Findroid** ❌
([findroid#612 open](https://github.com/jarnedemeulemeester/findroid/issues/612)),
**Infuse** ✅✅ and the only client with true **automatic version selection by device** (4K on ATV 4K,
1080p on ATV HD) plus remember-per-title choice ([Infuse 7.8](https://firecore.com/blog/infuse78-play-version)).
For Shield TV, **Wholphin** is worth knowing: a Jellyfin client with a built-in Seerr request flow that
exposes quality profile / server / root folder selection — gated on the same `Advanced Requests`
permission, so treat it as a B-style tool, not a play-time picker
([commit 77d7571](https://github.com/damontecres/Wholphin/commit/77d7571276efcddb170881c3eef0171e2a880e43)).

*Variants of A:*
- **A2 — Merge Versions plugin** ([repo](https://github.com/danieladov/jellyfin-plugin-mergeversions)):
  groups repeated movies/episodes into one item using Jellyfin's native version actions, keyed on
  provider IDs, no filesystem work. Downside: it is DB state, not git state — a config-PVC restore or
  a major upgrade (12.0 clears auto-grouped versions; plugins must be rebuilt for 12.x) silently
  removes the feature, and the plugin calls `VideosController` by reflection and "fails with a
  compatibility error" when action signatures change. Acceptable as a stopgap or as the fallback for
  titles the merge job doesn't cover.
- **A3 — same root folder for both instances**: rejected (Radarr deletes/upgrades across the sibling,
  Servarr and TRaSH both forbid shared roots).

**Effort:** one CronJob + script + a Jellyfin library path change. **Risk:** medium (naming/grouping
is brittle; verify with a two-file test folder before touching the real library).

### B. Request-time tier selection (cheap, works today, but not play-time)

Verified against the **Seerr v3.5.2 you already run** (`seerr-team/seerr`, the Feb 2026
Jellyseerr+Overseerr merge; Overseerr itself was archived 2026-02-15 at v1.35.0, Jellyseerr's repo was
renamed into Seerr):

- **There is no "enable 4K" toggle.** 4K is *derived* from service config:
  `movie4kEnabled = radarr.some(r => r.is4k && r.isDefault)` (`server/lib/settings/index.ts`). So in
  **Settings → Services**, edit each Radarr/Sonarr and tick **`4K Server`** on the `-uhd` instance and
  **`Default 4K Server`**; without a default-4K server the feature is simply absent. You get
  **Request** and **Request in 4K** as two buttons, not a dropdown.
- **Who may ask**: permissions **`Request 4K`** (1024) / `Request 4K Movies` (2048) /
  `Request 4K Series` (4096), plus `Auto-Approve 4K` (32768) variants
  (Settings → Users → *user* → Permissions). Seerr has **no user groups** — flat bitmasks.
- **Seerr's own page text is the design intent**: "You can connect multiple Radarr/Sonarr servers, but
  only two of them can be marked as defaults (one non-4K and one 4K)."
- **Do not grant `Advanced Requests` to the household** to expose a quality dropdown. It is a
  permission *bundle*: it hands over destination server, root folder, language profile **and arbitrary
  tags** ("leading to unpredictable behavior in the arrs, and change save paths, dirtying the backend"
  — ppfeister, Jellyseerr #1342). Restricting *which* profiles a user may pick is an **open request**
  ([seerr#2248](https://github.com/seerr-team/seerr/issues/2248), ported from Overseerr #3577; only a
  narrow language-only PR #3201 exists). Before v3.5.2 the gate was UI-only — PR #3674 (2026-11-01)
  fixed the API accepting `serverId`/`profileId`/`rootFolder`/`tags` from **any** requester. You are on
  the patched version; do not downgrade.
- **Override Rules (Settings → Services → Override Rules) set defaults, they don't restrict.** For a
  user with `Advanced Requests`, a rule only fills blanks; only **one** rule wins (picked by a
  "hacky way to prioritize rules / TODO: make this better" sort); and pre-3.5.2 rules were evaluated
  against the *default* server, not the 4K one actually requested (#3538). Use them to give a person a
  per-user default tier — the maintainers themselves recommend this instead of exposing choice
  (gauthier-th, #1737: "you can configure override rule for each users to define what quality profile
  is assigned to what user").
- **Tier count is hard-capped at 2 per title**: duplicate detection keys on `(tmdbId, mediaType,
  is4k)` (`server/entity/MediaRequest.ts`), and availability is two columns (`status`, `status4k`) —
  so FHD/UHD is a binary, not a profile list ([seerr#1737](https://github.com/seerr-team/seerr/issues/1737)).
- **Good news for your two-instance layout**: the well-known bug where the chosen quality profile is
  silently dropped applies to a title *already in that instance* — `addMovie` returns early when
  `movie.hasFile` ([#3729](https://github.com/seerr-team/seerr/issues/3729),
  [#3757](https://github.com/seerr-team/seerr/issues/3757), both open). That bites people who register
  **one** Radarr twice; with genuinely separate instances the 4K request lands as a new movie, so
  re-requesting an existing FHD title in UHD works.
- **Auto-request (Plex Watchlist) is non-4K only**, by design: "4K content must be requested manually."
- **Watch availability reporting with two tiers.** "Available" means available *in some tier*; the 4K
  badge (the reason most people want this) is still open in
  [discussion #3158](https://github.com/seerr-team/seerr/discussions/3158), and resolution-based
  scanning misreports when one instance serves both tiers
  ([PR#2227, open since 2025-12-13](https://github.com/seerr-team/seerr/pull/2227)).

**B2 — Oscarr** ([Arediss/Oscarr](https://arediss.github.io/Oscarr), v0.10.0, created 2026-03-23) is the
only portal whose headline feature *is* the requested UX: "Quality the user picks — your users choose
between SD, HD, 4K, or 4K HDR when requesting. Each quality maps to the right profile per service",
with quality-profile mappings per instance, unlimited Radarr/Sonarr servers, and condition-based folder
routing. It is a ~9-month-old single-maintainer project, so: interesting to trial in a namespace, not
to bet the household UX on yet.

You already run both instances, so **B is close to free to switch on** and is the most robustly
supported thing in this ecosystem. But it is not play-time choice, and the forum consensus is explicit
about why most installs *don't* hand 4K to users: bandwidth/transcoding and wasted disk. Do it
**alongside** A: request-time decides what lands on disk, play-time decides what a given viewing gets.

### C. Client-side tier preference (complement to A)

Put the "which tier do I want by default" logic in the player instead of the server: **Infuse** on
Apple TV (automatic selection per device type, long-press to override), **Kodi** with a version popup,
or a per-user **max bitrate** in Jellyfin user settings as a crude ceiling. This is the closest homelab
equivalent of the industry's "capability gating", and it is a zero-manifest change: it's a household
device-policy decision. Note Jellyfin has no ABR and no auto-version-per-device, so C only works where
the client is willing to implement it (Infuse).

### D. Tier by entitlement (two libraries, one visible per user)

Keep `movies/` and `movies-uhd/` as two Jellyfin libraries and grant UHD to yourself only. This is
literally the Movistar/Netflix model and the most-repeated forum advice for "I don't want remote
users touching 4K". It gives **no per-title choice** to the household, but costs nothing and never
breaks. Use as the interim state while A is built.

### E. Debrid / fileless (genuine menus, no disk)

The only place "pick 4K or 1080p for this title right now" is a first-class UI is the Stremio-protocol
ecosystem: **AIOStreams** (`perGroup(streams,'resolution',2,'2160p','1080p')` to show both tiers,
include/require/exclude by resolution and visual/audio tags — [docs](https://aiostreams.org/reference/stream-expressions/))
drives **Nuvio** (Tapframe's client), whose picker is grouped under **4K / 1440p / 1080p / 720p / SD**
headers with a "best 1080p" quick pick and Dolby Vision Profile 7→8.1 conversion on Apple TV
([Nuvio](https://nuvio.wiki/integrations/debrid)); or **zurg** with
[`acquisition.quality: [1080p, 4k]`](https://notes.debridmediamanager.com/zurg/guides/acquisition/),
which keeps one copy **per resolution** precisely "so a 1080p TV can play one without transcoding the
4K file". TorBox has account-level `stremio_resolution`/`stremio_quality`
([API](https://api-docs.torbox.app/operations/edit_user_settings)); MediaFusion exposes separate
Streaming Resolutions and Quality Filter ([configure](https://mediafusion.elfhosted.com/app)).

Caveats that matter more than the feature: **Real-Debrid's 2025–26 filters hit 4K/HDR hardest** — the
May 2026 `451 infringing_file` name filter cost users "50–70% of their libraries" per ElfHosted and
disproportionately blocked 4K/HDR tags ([TorrentFreak](https://torrentfreak.com/real-debrids-renewed-piracy-crackdown-follows-corporate-restructuring/),
[LitterBox](https://github.com/elfhosted/litterbox), [field data](https://corelab.tech/real-debrid-infringing-file-test-results/));
availability is someone else's cache; 4K remux needs 60–80 Mbps sustained; and it is unlicensed
content, with Spain actively enforcing (2026 Málaga sentences of up to 3 years for an IPTV operation,
[Policía Nacional/Europol 57 services dismantled](https://www.interior.gob.es/opencms/es/detalle/articulo/La-Policia-Nacional-participa-en-una-operacion-internacional-que-desmantela-57-servicios-de-IPTV-ilegal-y-rastrea-mas-de-26-millones-de-euros-en-criptomonedas)).
Riven — the obvious "debrid *arr" — has been **frozen upstream since 2026-04-11** and actively
*removed* per-resolution profiles in favour of one "best" pick ([PR#1170](https://github.com/rivenmedia/riven/pull/1170)),
so it is the opposite direction.

### F. Replace the two instances with a version-aware app

Two projects are built on the exact insight that one title should have N quality libraries:

- **nexcrate** ([repo](https://github.com/DerKezorm/nexcrate), v1.7.3, AGPL-3.0, already in the TrueNAS
  catalogue): "**Versions:** a movie or a show can have several versions, each with its own profile
  and folder. **No second instance for 4K.**" Search decisions are per version; Bazarr sees each
  version as a separate entry (which fixes your subtitle problem structurally); `release.nex`
  sidecars make the library re-importable without the DB — very GitOps-compatible.
- **Theatarr** ([repo](https://github.com/theatarr/theatarr), created 2026-11-09, **alpha**): "one title
  list with several libraries per title (4K and 1080p, remux and WEB, anime)", TRaSH profiles built in,
  and it **serves Radarr-/Sonarr-compatible APIs so Seerr keeps working**. Architecturally the right
  answer; maturity is not there yet.

Both are young and single-maintainer. Reasonable to watch, not to adopt now — but they are the reason
to avoid deepening investment in bespoke merge tooling beyond what's needed.

### G. Managed / hosted alternatives (mostly a dead end for this goal)

- **Seedboxes** (Ultra.cc, Seedhost, Bytesized, Whatbox, DediSeedbox, Seedbox.fr) resell a one-click
  Radarr with **one admin-chosen profile**; none offer per-title quality choice as a feature. Also
  note storage/upload meters, and that 4K-remux-tolerant profiles "will fill any plan on the market".
- **ElfHosted** is the closest to arr-as-a-service (BYO storage, managed k8s, debrid-backed,
  [pricing](https://docs.elfhosted.com/pricing/)); notably it is the only product that **prices HD vs
  4K concurrency** as a capacity dimension (e.g. Hobbit $39/mo = 4×HD / 2×4K) — but that is a
  transcode/bandwidth budget, not a picker.
- **App catalogues**: TrueNAS has the most relevant entries (Seerr, Recyclarr, Profilarr, Clonarr,
  **nexcrate**); Umbrel's own Radarr listing is the one that states the one-file-per-movie limit;
  Elestio (managed Jellyfin, Terraform provider) and Cloudron (Jellyfin/Emby, arrs only as custom
  apps) don't add anything; PikaPods has **no** *arr or media server at all.
  For a k3s+ArgoCD tree, none of these beat what your repo already declares.
- **"Preloaded" Plex/Jellyfin services** are commercial redistribution of copied works, with your
  library's existence tied to the operator's accounts. Not recommended and not named here. Every
  legitimate provider says "bring your own library" — that phrase is the tell.

### Comparison

| | Play-time choice | Request-time choice | No disk | Ops cost | Fits your stack |
|---|---|---|---|---|---|
| **A** Jellyfin merged view + versions | ✅ | – | ❌ | medium | ✅✅ |
| **A2** Merge Versions plugin | ✅ | – | ❌ | low | ✅ (fragile) |
| **B** Seerr `4K Server` + `Request in 4K` | – | ✅ | ❌ | low | ✅✅ |
| **B2** Oscarr (quality tiers as a feature) | – | ✅✅ | ❌ | low-med | ⚠️ young |
| **C** Infuse/Kodi tier preference | ✅ | – | ❌ | none | ✅ |
| **D** UHD library per-user | – (entitlement) | – | ❌ | none | ✅ |
| **E** Debrid (Nuvio/AIOStreams, zurg) | ✅ | partly | ✅ | medium + external risk | ⚠️ new substrate |
| **F** nexcrate/Theatarr | ✅ | ✅ | ❌ | rewrite | ⚠️ immature |
| **G** Managed | – | partly | varies | low | ✖️ |

## 4. Recommended shape

1. **Now, UI-only (no manifests):** Seerr **Settings → Services** → on `radarr-uhd`/`sonarr-uhd` tick
   **`4K Server`** + **`Default 4K Server`**, set their Quality Profile/Root Folder; then grant
   **`Request 4K`** (and optionally `Auto-Approve 4K`) per household user. That alone gives the
   **Request / Request in 4K** two-button choice — do **not** grant `Advanced Requests`. Keep two
   Jellyfin libraries only if you want D as the interim play-time UX.
2. **Main change:** build **A** as a `media-merge` CronJob in `apps/media/` (see §7 for the one now in
   this tree):
   - read `/api/v3/movie` / `/api/v3/series` + file quality from all four *arr services, using the
     **existing `unpackerr-secret`** in this namespace (it already carries exactly these four API keys —
     duplicating them in a new `SopsSecret` would only create a value that can drift on rotation);
   - for each TMDB/IMDb id present in **both** tiers, create
     `library/movies/<Folder> (<year>) [imdbid-…] / <same name> - FHD.mkv` and `… - UHD.mkv` as
     **hardlinks**, plus sidecar subtitle/nfo links;
   - **skip** titles present in only one tier (they simply stay single-version — no duplicate tile,
     since the other roots are no longer scanned);
   - only link files Radarr/Sonarr report as imported (never a half-written download);
   - re-run on a schedule (or `watch` mode); idempotent + GC of stale links.
   - switch the Jellyfin library path to `/data/media/library`, keep it `readOnly: true`.
3. **Pick the label scheme deliberately.** `- FHD` / `- UHD` → FHD default (no digits ⇒ alphabetical).
   If you instead enable Jellyfin's GPU path (`runtimeClassName: nvidia`, the commented lines in
   `jellyfin.yaml`, and the free `requests.nvidia.com/gpu: 1` in `resourcequota.yaml`), you can afford
   `- 2160p` / `- 1080p` and let 4K be the default with tone-mapped fallback. **Right now the GPU is
   commented out, so 4K-as-default means CPU transcode — keep FHD first.**
4. **Verify before rollout** (this is where the pattern breaks): a throwaway two-file test folder,
   rescan, and confirm (i) one tile, (ii) dropdown shows `FHD`/`UHD` and not full filenames, (iii) the
   default is FHD, (iv) Spanish subtitles appear on both versions, (v) play-state syncs across versions
   (12.x propagates watched state per version group).
5. **Bound the disk**: alert on actual free space; do **not** reach for
   `requests.storage`. The tiers share one `media-pvc`, so a namespace storage
   quota cannot bound them — §8.1 explains the arithmetic and points at
   `apps/monitoring/media-disk-alerts.yaml`. Today nothing limits `movies-uhd/`
   growth, the tier doubles capacity need, and HDD prices are up in 2026 —
   "duplicate what gets used, not what's possible".
6. **Household comms**: the picker is per-device. Tell the Apple TV users to use Infuse (long-press
   Play, or automatic selection) and note Findroid can't choose at all.

## 5. Stack issues found while reviewing (independent of the quality question)

| Finding | Evidence | Impact |
|---|---|---|
| **Bazarr is one instance for two Radarrs + two Sonarrs** | `apps/media/bazarr.yaml`; Bazarr refuses multiple *arr instances (duplicate `radarrId` PKs) — [bazarr#404](https://github.com/morpheus65535/bazarr/issues/404), [#156](https://github.com/morpheus65535/bazarr/issues/156) | The UHD tier likely gets no subtitles; a second Bazarr is required by the same rule Radarr's two-instance design forces |
| **`subgen` and `whisper` mount no media and no API keys** | only `subgen-model-cache-pvc` at `/cache` + `WHISPER_MODEL`/`TRANSCRIBE_DEVICE`/`HF_HOME` in `apps/media/subgen.yaml` | Generated subtitles cannot be produced for either tier; needs the media PVC mounted (and path agreement with whatever library root Jellyfin sees) |
| **No `requests.storage` in the namespace quota** | `apps/media/resourcequota.yaml` has cpu/memory/gpu/pods only | Nothing stops the UHD tier filling the 15 TiB `media-pv` |
| **Path truth lives in PVCs, not git** | Bazarr/Cleanuparr/Seerr/Jellyfin connection + library config are in-container UI state | Any root-folder change (including adopting `library/`) needs manual UI edits that ArgoCD can't reconcile or roll back — worth writing into `docs/` as a runbook, or moving toward Configarr/Profilarr-style declarative profiles and a config-as-code plugin |
| **Two instances double indexer/download work** | Prowlarr syncs both; [TRaSH Sync guide](https://trash-guides.info/Radarr/Tips/Sync-2-radarr-sonarr) | Same release can be grabbed twice and tracker API/ratio is spent twice; per-instance download categories are mandatory, and a sync list (TRaSH option 2, profile-based) should define which titles get a UHD copy |
| **Jellyfin 12.x upgrade hazard** | [12.0 release post](https://jellyfin.org/posts/jellyfin-release-12.0/): mandatory full scan **clears auto-grouped alternate versions**; 10.11 plugins won't load; `/emby/` removed | The version-grouping feature must be **re-created after each major upgrade** — argue for the generated-view approach (re-runnable job) over DB-only plugin merging |
| **Sonarr pinned at v4, Seerr supports v3/v4 only** | `lscr.io/linuxserver/sonarr:4.0.20.3014-ls7`; Seerr docs state "Radarr/Sonarr v3 & v4", it hardcodes `/api/v3`, and Sonarr v5 now ships `Sonarr.Api.V5` with version-aware selection still an **open** PR ([#3686](https://github.com/seerr-team/seerr/pull/3686)) | The Renovate config automerges only non-breaking updates and keeps majors for manual review, so a Sonarr v5 bump will arrive as a PR — re-test Seerr request routing (and per-season monitors, v5's release profiles) before merging it |

## 6. Measured against the live cluster (Dec 2026)

The open questions from the first draft are now answered by reading the four instances' APIs
in-cluster (the ingress paths are behind Authelia, so only the `*-service` DNS names work):

| Measurement | Result |
|---|---|
| Free space on `media-pv` | **2.6 TiB free of 15 TiB (82% used)** — hardlinks are not optional, they are the only affordable mechanism |
| `radarr` (FHD tier) | 52 titles, 48 with files, **1.28 TB**; profiles present: `FHD` + `Remux 2160p (Combined)` |
| `radarr-uhd` | 125 titles, 117 with files, **6.08 TB**; profiles are the Radarr defaults + `UHD` (no `FHD` profile) |
| **Movies owned in both tiers** | **46 of 48 FHD titles** (71 UHD-only, 2 FHD-only) → a version picker is worth building |
| Folder names agree across the two roots? | **Yes, 46/46** identical basenames (`Dune (2021)`, `Ant-Man (2015)`, …) |
| Distinct FHD+UHD *labels* after tier detection | **43** — three titles have a 2160p file on the FHD instance (`Thor: Ragnarok`, `Obsession`, `Thor: Love and Thunder`), so both copies collapse to one UHD version |
| Series | `sonarr` 4 (3 with files) vs `sonarr-uhd` 13 (12); episode links 610 FHD + 414 UHD; `The Last of Us` exists in both |
| Naming actually in force | `renameMovies: false`, `movieFolderFormat: {Movie Title} ({Release Year})`, `standardMovieFormat: {Movie Title} ({Release Year}) {Quality Full}` — **no provider ID anywhere**, and files keep their scene names, which is why nothing groups today |
| Sonarr folder format | `seriesFolderFormat: {Series Title}` — no year, no ID |
| Sidecars | 82 Spanish `.srt` files reachable for relinking (TV mostly, plus `Obsession (2026)` in `movies-uhd`) |
| Odd case | `Saw (2004)` holds a bare `00278.m2ts` with unparseable resolution → labelled from the instance it came from, not from the file |
| Hardlinks as uid 1000 | Verified in-cluster: `ln` succeeded, `Linkcount 3`, no extra bytes |

Still unconfirmed: whether `radarr-uhd` mirrors titles from `radarr` via a sync list (it holds *more*
titles than the FHD instance, so it looks independently curated — check Settings → Import Lists),
Seerr's unshipped 4K badge ([discussion #3158](https://github.com/seerr-team/seerr/discussions/3158)),
and Cleanuparr covering both instances.

## 7. Implemented: `media-merge` (live since 2026-12-05)

Added in this change:

- **`apps/media/media-merge.yaml`** — CronJob (every 30 min, `Forbid`, 900 s deadline), ConfigMap
  holding `merge_versions.py`, and a `media-merge-egress` NetworkPolicy matching the existing
  egress-restricted group. Credentials come from the existing `unpackerr-secret` (same four keys,
  same namespace — a second `SopsSecret` would just be another copy able to drift).
  Registered in `apps/media/kustomization.yaml`.
- The job reads all four *arr APIs and builds `/data/media/library/{movies,tv}/<Title> (<Year>)
  [imdbid-…]` with one **hardlink per tier** named `<that folder name> - FHD.mkv` / ` - UHD.mkv`, plus
  subtitle/audio sidecars renamed to match each version, and refuses to run if `LIBRARY_ROOT` is
  inside a source root.
- **Cleanup rule:** a hardlink carries no record of its source, so the job cannot decide ownership by
  inspecting a target — an earlier revision compared mount paths against `realpath` output, which
  never matched and left pruning as dead code. It now claims only entries matching its own
  `<name> - FHD|UHD.` pattern **with link count ≥ 2**, and reports anything else as `kept` instead of
  deleting it. Verified by planting a stale sidecar and an orphan title folder: both flagged for
  pruning, the 1268 live links untouched, 0 warnings.

Verified before committing: `kustomize build apps/media | kubeconform -strict -kubernetes-version
1.35.0` (78 resources, 0 invalid; the three new ones valid), `check-sops-encrypted.sh` passes, the
embedded script is byte-identical to the reviewed source, and a **live dry run** inside the cluster
planned 1268 links with 0 collisions and 0 warnings.

### Cutover runbook

Nothing in git can change Jellyfin's library paths (that is UI state in `jellyfin-config-pvc`), so
**steps 4–6 are manual**. Steps 1–3 are done.

1. ✅ **Backed up Jellyfin off-node** (2026-12-05). `media-config-backup` is still `suspend: true`
   with no restic repository, and Jellyfin's own `/config/data/SQLiteBackups` was **empty**, so this
   was the only copy. `/config` is ~2.6 GB (2.3 GB of it `metadata/`), streamed to another host and
   verified with `gzip -t` + a member check for `config/data/jellyfin.db`. `jellyfin.db-wal` was
   0 bytes at the time, so the hot copy is consistent. **Enable restic as a real follow-up.**
   ```
   ssh <server> 'k3s kubectl -n media exec deploy/jellyfin -- tar cf - /config' | gzip -1 > jellyfin-config.tgz
   ```
2. ✅ Merged and synced (`media-stack` app Synced/Healthy), then dry-ran the deployed job:
   `planned=1268`, `warnings=0`.
3. ✅ `MERGE_DRY_RUN` set to `"false"` and the job re-triggered; `library/` built from both tiers.
4. In Jellyfin **Dashboard → Libraries**: add the `movies` library path `/data/media/library/movies`
   (and `/data/media/library/tv` for shows), verify a known dual-tier title (`Dune`) shows **one** tile
   with a two-entry version dropdown, then remove the old paths `/data/media/movies`,
   `/data/media/movies-uhd`, `/data/media/tv`, `/data/media/tv-uhd`. Trigger a library scan.
   If Jellyfin offers to delete files for the removed items, **decline** — and note that item IDs are
   path-derived, so this is a re-identification: watched state survives through the IMDb/TMDb user
   data keys, but expect a long scan and a trickplay/transcode-cache rebuild.
5. Check the four behaviours the design depends on: dropdown labels read `FHD`/`UHD` (not filenames),
   **FHD is the default**, Spanish subtitles appear on *both* versions, and marking played propagates
   across the version group.
6. Tell the household where the choice lives: Web/Android TV/Kodi/Swiftfin show the picker;
   **Findroid does not**; **Infuse** can choose per device automatically.

**Rollback** is cheap: re-add the old library paths in Jellyfin and delete `library/` — the job never
modifies a file inside a `*arr` root, and its links are disposable. The merged view also *self-heals*
after a Jellyfin major upgrade (12.0 clears auto-grouped versions), because the next scheduled run and
scan rebuild the grouping from filenames — an advantage over the Merge Versions plugin, whose grouping
lives only in the database.

### Follow-ups this exposes (not done here)

- **71 titles exist only in 4K.** For those, "FHD default" cannot happen and a non-4K device still
  means a CPU transcode. Options: enable the GPU path in `jellyfin.yaml` (the quota has a free
  `requests.nvidia.com/gpu: 1`), or generate 1080p SDR siblings for the titles people actually rewatch
  (~1–3 GB each ≈ 150–250 GB of the 2.6 TB free).
- **Add `requests.storage`** to `apps/media/resourcequota.yaml` so the UHD tier cannot fill the array.
- **A second Bazarr** (or nexcrate-style per-version tracking) so the UHD tier gets subtitles.
- **`subgen`/`whisper` still mount no media** — worth fixing in the same pass, since generated
  subtitles would otherwise land next to source files the merged view does link.


## 8. Follow-up: subtitles for the UHD tier, and a capacity guardrail

### 8.1 A correction to §4 step 5

`requests.storage` would have been the wrong instrument. It sums **PVC requests**,
and this namespace already requests **~15.1 Ti** (the single shared `media-pvc`
at 15 Ti plus a dozen small config PVCs) while only 12 Ti is actually written.
Setting a quota near real usage would have put the namespace over-quota on paper
without bounding a single 4K grab; setting it above 15.1 Ti would only stop
somebody adding another volume. Because all four tiers share one PVC, *no*
namespace-level storage quota can limit `movies-uhd/`.

So capacity is now **alerted**, and `apps/media/resourcequota.yaml` carries a
comment saying why it has no storage rule:

- `apps/monitoring/media-disk-alerts.yaml` (same shape as `gpu-alerts.yaml`,
  labelled `release: kube-prometheus-stack` so the chart picks it up):
  `MediaDiskSpaceLow` (< 1 TB, 30m, warning), `MediaDiskSpaceCritical`
  (< 400 GB, 10m, critical — fewer than five 4K remuxes), and
  `MediaDiskFillingFast` (`predict_linear` over 6h hitting zero within 24h) to
  catch an import/re-download loop ahead of the static thresholds.
- Metric verified live: `node_filesystem_avail_bytes{job="node-exporter",
  mountpoint="/mnt/media"}` = 2.79 TB, ext4 on `/dev/md0`.
- Real enforcement below the alert line would need filesystem project quotas, and
  this is **ext4**, not xfs — so it is not a manifest change. If hard limits ever
  become necessary, the honest options are a separate mount/volume per tier or
  raising each *arr instance's Settings → Media Management → **Minimum Free Space**
  above the largest expected grab (that is UI state, not git).

### 8.2 `bazarr-uhd` — the UHD tier gets subtitles

`apps/media/bazarr-uhd.yaml` (+ `bazarr-uhd-config-pvc` in `pvc.yaml`, ingress
`bazarr-uhd.home.romangzz.com` behind the same Authelia middleware as `bazarr`).
The reason is the same constraint that produced the two *arr instances: **Bazarr
cannot attach two Radarr/Sonarr instances in one install**, because its tables key
on the *arr instance id ([bazarr#404](https://github.com/morpheus65535/bazarr/issues/404),
[#156](https://github.com/morpheus65535/bazarr/issues/156); the maintainers' answer
is to run multiple instances). Until now everything in `movies-uhd`/`tv-uhd` relied
on embedded subtitles only.

How it fits the merged view: `bazarr-uhd` writes sidecars into its own **source**
root, and `media-merge` relinks them under the version's prefix — so each Jellyfin
version carries the subtitles that belong to that file. The dry run already proved
this path works: it relinked 82 sidecars, including
`Obsession (2026) - UHD.es.srt` from `movies-uhd/`, and normalised a
`[HorribleSubs] … - 01 [1080p].mkv` anime file to `S01E01 - FHD`.

Quota headroom measured before adding the pod: memory limits 20.8/28 Gi, requests
5216 Mi/14 Gi, 16/40 pods — the new instance (256 Mi request, 1 Gi limit) fits.

One-time **UI** setup after it starts (Bazarr keeps connections in its config DB,
same non-declarable trade-off as the rest of this stack; commands in the file's
header comment): point it at `http://radarr-uhd-service:7878` and
`http://sonarr-uhd-service:8989` using `RADARR_UHD_API_KEY`/`SONARR_UHD_API_KEY`
from `unpackerr-secret`, then mirror the FHD instance's language/profile settings.

### 8.3 Two things worth noting for the next pass

- `apps/media/subgen.yaml` says Jellyfin "already claims" the namespace's single
  `requests.nvidia.com/gpu: 1` slot. It does not — the live quota shows
  `requests.nvidia.com/gpu: 0` used, because the GPU lines in `jellyfin.yaml` are
  commented out. That comment should be corrected together with actually enabling
  hardware transcoding (which is also the fix for the 71 UHD-only titles in §7).
- `subgen`/`whisper` still mount **only** their model cache: no media PVC, no
  Jellyfin/*arr API keys. So generated subtitles cannot be written for either
  tier, and once they can, their target paths have to agree with the roots the
  merge job links from.

## Sources

- Servarr wiki / TRaSH Guides: [multiple instances](https://wiki.servarr.com/radarr/installation/multiple-instances),
  [sync two Radarrs](https://trash-guides.info/Radarr/Tips/Sync-2-radarr-sonarr),
  [quality profiles](https://trash-guides.info/Radarr/radarr-setup-quality-profiles/),
  [recommended naming](https://trash-guides.info/Radarr/Radarr-recommended-naming-scheme/),
  [hardlinks](https://trash-guides.info/File-and-Folder-Structure/Hardlinks-and-Instant-Moves/)
- Jellyfin: [Movies docs](https://jellyfin.org/docs/general/server/media/movies/),
  [12.0 release post](https://jellyfin.org/posts/jellyfin-release-12.0/),
  [#17664 primary version API](https://github.com/jellyfin/jellyfin/issues/17664),
  [PR#16239 episode versions](https://github.com/jellyfin/jellyfin/pull/16239),
  [Merge Versions plugin](https://github.com/danieladov/jellyfin-plugin-mergeversions),
  [feature #508](https://features.jellyfin.org/posts/508/smartly-handle-multiple-qualities-of-the-same-movie)
- Plex [multi-version](https://support.plex.tv/articles/200381043-multi-version-movies/) /
  [editions](https://support.plex.tv/articles/multiple-editions/); Emby
  [movie naming](https://emby.media/support/articles/Movie-Naming.html);
  Infuse [Play version](https://firecore.com/blog/infuse78-play-version)
- Request layer: [Seerr services docs](https://docs.seerr.dev/using-seerr/settings/services),
  [Seerr](https://github.com/seerr-team/seerr), [Seerr release notes](https://docs.seerr.dev/blog/seerr-release),
  [Seerr request API](https://docs.seerr.dev/api/create-new-request/),
  [#2248 profile allow-list (open)](https://github.com/seerr-team/seerr/issues/2248),
  [#3674 API permission enforcement](https://github.com/seerr-team/seerr/pull/3674),
  [Oscarr](https://arediss.github.io/Oscarr),
  [Overseerr docs (archived)](https://docs.overseerr.dev/using-overseerr/settings),
  [Ombi](https://docs.ombi.app/settings/all-the-arrs)
- IPTV/OTT standards: [RFC 8216](https://datatracker.ietf.org/doc/html/rfc8216),
  [Apple multivariant](https://developer.apple.com/documentation/http-live-streaming/creating-a-multivariant-playlist),
  [APNIC how IPTV works](https://blog.apnic.net/2022-06-03/how-does-iptv-work),
  [Threadfin](https://github.com/Threadfin/Threadfin), [Dispatcharr](https://dispatcharr.github.io/Dispatcharr-Docs/channels/),
  [iptv-org](https://github.com/iptv-org/iptv/blob/master/docs/playlists.md),
  [RTVE UHD](https://tmbroadcast.es/rtve-en-uhd), [Movistar 4K](https://ayuda.movistarplus.es/s/article/calidad-4k-en-la-app),
  [Mux resolution control](https://www.mux.com/docs/guides/control-playback-resolution)
- Debrid: [zurg acquisition](https://notes.debridmediamanager.com/zurg/guides/acquisition/),
  [AIOStreams expressions](https://aiostreams.org/reference/stream-expressions/),
  [Nuvio](https://nuvio.wiki/integrations/debrid), [ElfHosted](https://docs.elfhosted.com/),
  [Riven](https://github.com/rivenmedia/riven), [nexcrate](https://github.com/DerKezorm/nexcrate),
  [Theatarr](https://github.com/theatarr/theatarr),
  [TorrentFreak on RD filtering](https://torrentfreak.com/real-debrids-renewed-piracy-crackdown-follows-corporate-restructuring/)
