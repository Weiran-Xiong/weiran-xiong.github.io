# Visitor map

GitHub Pages serves the homepage from `main`. The [Visitor map workflow](https://github.com/Weiran-Xiong/weiran-xiong.github.io/actions/workflows/visitor-map.yml) is scheduled for 06:23 and 18:23 China Standard Time (22:23 and 10:23 UTC). GitHub may queue scheduled runs. The workflow publishes the following files to the separate `visitor-map` branch.

- [cities.json](https://raw.githubusercontent.com/Weiran-Xiong/weiran-xiong.github.io/visitor-map/cities.json) stores cumulative city totals, the archive cutoff date and country coverage.
- [cities/](https://github.com/Weiran-Xiong/weiran-xiong.github.io/tree/visitor-map/cities) contains dated city checkpoints. The latest valid file can restore a missing `cities.json`.
- [world.svg](https://raw.githubusercontent.com/Weiran-Xiong/weiran-xiong.github.io/visitor-map/world.svg) supplies the map geometry, markers and summary counts. It also serves as the static fallback.
- [flag-counter.json](https://raw.githubusercontent.com/Weiran-Xiong/weiran-xiong.github.io/visitor-map/flag-counter.json) holds the latest verified country counts, visitor total and pageviews.
- [flag-counter.svg](https://raw.githubusercontent.com/Weiran-Xiong/weiran-xiong.github.io/visitor-map/flag-counter.svg) is a standalone image with the snapshot date and totals.
- [flag-counter/](https://github.com/Weiran-Xiong/weiran-xiong.github.io/tree/visitor-map/flag-counter) holds daily `YYYY-MM-DD.json` snapshots in China Standard Time. A second successful run on the same day updates that day's file. Earlier revisions remain in Git history.

## Flag Counter backup and recovery

The workflow reads the public country list and lifetime totals before Google authentication. It never requests the counting image. Pushes to the backup code, counter configuration or workflow on `main` refresh the counter archive and country coverage. Scheduled and manual runs then request new city data from GA4. Each retry reads a fresh country list and a public history report. The 7-, 30- and 90-day views share the same cumulative totals. The workflow retries after 5, 20 and 60 seconds and reports persistent errors in **Check and archive Flag Counter totals**. The map can still update.

When the lifetime header is missing, the collector checks the second page of the same report if it is linked. It can also calculate changes from consecutive daily rows going back to a verified snapshot of the same counter. The optional `report_day` field stores the service date and the visitors and views already counted on that date. The service date can differ from the Shanghai archive date. Subtracting the partial day avoids counting it twice. A gap prevents this calculation, and conflicting results trigger a retry. The visible daily table alone may cover only part of the counter's lifetime.

The [verified recovery snapshot](flag-counter-recovery.json) fills the December 24, 2026 gap only if the existing archive is older and uses the original counter. Its daily counts can also anchor older archives while December 24 remains in the history table. The workflow stages this snapshot separately so a failed live request cannot erase it. Existing snapshots from that day or later take precedence.

The first report must match or exceed the [initial totals](flag-counter-baseline.json). Later reports must also preserve all previous countries and cumulative counts. A missing page, duplicate country, total mismatch or decrease fails the backup. Check the failed run in Actions and retry after checking the source. No individual visits are stored. Differences between public snapshots may reveal daily changes.

The homepage uses the [Mini counter](https://flagcounter.com/faq.html) next to the map credits. Its image links to the live statistics and records visits using the configured counter ID. The image shows live pageviews for the active counter. These can differ from the latest archived totals in the statistics bar. The archive still collects all country codes. If the image fails to load, a link to the last published snapshot takes its place. Set `flag_counter_archive: true` in `_config.yml` to omit the live request until the counter is usable again.

To recover a past image locally, download the corresponding daily JSON and run `python .github/visitor-map/restore.py YYYY-MM-DD.json recovered.svg`. The image uses two-letter codes and can be opened offline. This recovers a display of the totals. It cannot restore records on Flag Counter's servers.

### Replacing a lost counter

1. Check the last good `flag-counter.json` and the dated snapshots. Keep the existing `visitor-map` branch and both baseline files.
2. Create a fresh counter for this site only. In [the active counter configuration](../../_data/flag_counter.json), set `id` to its case-sensitive ID and `server` to the host prefix in the new embed code (for example, `s05`). Leave `first_id` unchanged. Keep `flag_counter_archive` off to load the new counter.
3. Publish to `main`. The site and workflow share the same configuration. After the new counter records its first visit, check the next successful backup. If needed, run **Actions → Visitor map → Run workflow** on `main`.

The first successful switch preserves the previous total as one entry in `generations`. Each successful report replaces the entry for its own ID. The archive sums those entries by country and for pageviews. Retries and reused IDs cannot add the same snapshot twice. Use nonoverlapping, site-specific counters. There is no cross-counter visitor identification, and visits lost before a successful snapshot cannot be recovered.

After a switch the map shows the combined visitor and pageview totals from the latest successful backup. The official service tracks the active counter only. A decrease under the same ID requires investigation and will never start a new generation automatically.

## Configuration

1. Create a dedicated property in [Google Analytics](https://analytics.google.com/analytics/web/). Set its time zone to UTC+8 and add a web stream for `https://weiran-xiong.github.io`. Review the site's privacy notice and consent settings before enabling collection.
2. Set `google_analytics_id` in the site's `_config.yml` to the [measurement ID](https://support.google.com/analytics/answer/12270356?hl=en) starting with `G-`. The site already includes the tag template. Set `property_id` in [settings.json](settings.json) to the [numeric property ID](https://developers.google.com/analytics/devguides/reporting/data/v1/property-id). Keep both IDs as strings.
3. Create a dedicated [Google Cloud project](https://console.cloud.google.com/projectcreate). Upload [setup-cloud.sh](setup-cloud.sh) to [Cloud Shell](https://shell.cloud.google.com/) and run the following command with the project ID.

   ```sh
   tr -d '\r' < setup-cloud.sh | bash -s -- YOUR_PROJECT_ID
   ```

   The script enables the Analytics Data API and authentication services. It creates a service account and configures [Workload Identity Federation](https://cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines) for scheduled and manual runs of this repository's map workflow on `main`. Use a fresh project to avoid reusing existing identities. The script creates no private keys and grants no project administration or Analytics permissions.
4. Copy `project_id` and `project_number` from the script output into `settings.json`. In GA4, open **Admin → Property access management** and grant the service account the [Viewer role](https://support.google.com/analytics/answer/9305587?hl=en) on the property. Leave email notifications off for the service account.
5. Push the configuration to `main`. In **Actions → Visitor map**, select **Run workflow** on `main` or wait for the next scheduled run. The workflow checks the ID formats before contacting Google. Permissions and reports can take time to become available.

## Coverage and marker sizes

The workflow filters GA4 [screenPageViews](https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema) by hostname and groups views by country or region code and city. Repeat views count. Flag Counter maintains its own pageview total. Differences in collection, blocking and reporting times can affect the two sources.

- **Countries / regions** counts distinct two-letter codes across GA4 and the [Flag Counter country summary](https://s01.flagcounter.com/countries/cRvL/). The map keeps the union of previous codes, valid GA4 country codes and verified counter generations. A counter change leaves all prior country coverage intact. New codes count toward coverage immediately.
- **Mapped cities** counts distinct plotted locations, including representative cities. A country can contribute to coverage even when its city is missing or cannot be located. Cities with the same normalized name and country code can share a marker.
- **Marker size** follows a fixed logarithmic curve. Each city's weight combines cumulative GA4 views with its historical or representative weight, if any. Rebuilding the map applies that weight once. The archive fields `totals` and `archived` contain only GA4 counts. The separate `display_totals` field keeps the highest observed total for each city, so later corrections can leave a larger marker than the current report would show. The display values never feed back into the next GA4 calculation.

### Delayed representative markers

For each new region in a validated Flag Counter snapshot, the workflow saves its first observation time in `flag_counter.first_seen`. This is a snapshot timestamp. The original visit time is unknown. The [first archived TW observation](https://github.com/Weiran-Xiong/weiran-xiong.github.io/commit/02ff093471e218288fcf3d05d7a0683c7a044ef7) predates this feature and supplies its initial timestamp.

On the first successful GA4 refresh at least 48 hours later, a region without a named city or historical marker receives one representative point. The map uses the regional capital listed by GeoNames, such as Taipei for TW, or the largest available city if the capital cannot be located. Regions without coordinates still count toward coverage. A named GA4 city takes precedence even if its coordinates are unavailable.

The selected city persists in `flag_counter.representatives`. It contributes one display unit on each render. Later GA4 views for the same city enlarge that point. A different city receives its own point. Representative locations are illustrative and never change GA4 counts or Flag Counter totals.

### Historical coverage

The initial `flag_counter.countries` list contains eight codes recorded on 22 December 2026. The workflow stores subsequent additions in the `flag_counter` field of `cities.json`.

Flag Counter provides country-level data. The `flag_counter.historical_city_weights` entries in `settings.json` assign illustrative locations to this coverage. They cannot establish an individual visitor's city or institution.

| Coverage | Initial display weights |
| --- | --- |
| JP, US, DE, HK, JO, GB, SG | 9, 5, 4, 2, 1, 1 and 1 respectively, distributed across representative cities |
| CN | Guangzhou and Shanghai use GA4 data. Beijing, Chengdu, Wuhan, Changchun, Shenzhen and Nanchong each have one illustrative unit. The 14 visitors counted by Flag Counter add no further weight. |

## City archive and recovery

The archive accumulates across calendar years. Each run fills gaps since the last cutoff and queries the most recent four calendar days again to capture late reports. Earlier corrections require a separate rebuild. The configured start date is 1 December 2026. Available data begins when GA4 collection starts.

Each run saves a checkpoint of the latest validated city data and country coverage before Google authentication. Its filename records the backup day, even when the last successful GA4 report is older. An unavailable GA4 service leaves the reporting cutoff unchanged. An incomplete report, a lower total or a lost marker stops the city update. The next successful run queries the gap from the saved cutoff. City-level data depends on what GA4 collects and makes available. Locations without usable coordinates remain in the JSON.

Keep `property_id`, `hostname` and `start_date` consistent with the archive. The build stops if the source changes or cumulative views decrease. Back up `cities.json` and `world.svg` together and restore them from the same commit if needed. If [GitHub disables the scheduled workflow](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows) after prolonged inactivity, re-enable it in Actions and run it manually.

The public archive contains aggregates. Comparing revisions may reveal daily changes by city. The reporting query requests no user identifiers, IP addresses or individual visit timestamps. GA4 collection settings remain separate.

## Interactive map

The homepage shows the map independently of the tracking tag. If GitHub and the CDN both fail, it uses the [bundled map](../../assets/visitor-map/archive.svg) from 22 December 2026. A returning browser can reuse more recent public markers stored locally, subject to a 65,536-character limit. The saved view is labeled in the credits. Refresh the bundled file from a verified two-column `world.svg` when updating the site.

The statistics bar reads **Visitors** and **Pageviews** from the latest validated Flag Counter snapshot. These figures refresh with the scheduled backups and can lag the live counter. Repeat visits can count again after the counter's visitor filter expires. If both snapshot sources fail validation or are unavailable, the map retains its coverage figures without showing placeholder traffic totals. **Countries / regions** covers the union of archived regional codes and GA4 coverage. **Mapped cities** counts displayed locations, including representative points. Neither city weights nor GA4 view counts contribute to the traffic figures.

The statistics bar and map span the full article column and align with the section headings. The interactive map uses a 2∶1 viewport and a [Miller cylindrical projection](https://proj.org/en/stable/operations/projections/mill.html) from 84° N to approximately 58° S at the default zoom. The client projects terrain, water, boundaries, labels and markers together. The static SVG uses an equirectangular projection. The client reads the first two summary values from both current and older three-metric exports.

- Hover over, tap or focus a marker to see its city and country. Select a group of nearby markers to zoom in. Marker centers stay at their GeoNames coordinates.
- Double-click the map background or use **+** to zoom in. Drag or scroll when zoomed in. Select **Reset view** or press **Esc** to return to the overview.
- Solid lines show international borders. Dashed lines show first-level administrative boundaries. Regional and city names appear as space permits. Basemap labels provide geographic context independently of visitor markers.
- Tooltips use `USA`, `UK` and `Singapore` as short labels. Cities in Hong Kong, Macao and Taiwan use `China`. The renderer also checks coordinates with the source code `IN` against the map's China polygon. Display labels leave the underlying coverage codes unchanged.

### Geographic assets and caching

The overview uses `world.json`, `ocean.webp` and `relief.webp` under `assets/visitor-map/`. Zooming in requests a subset of the 60° grid. The first zoom preloads administrative boundaries and labels near the center of the next view. Each view draws available boundaries immediately and fetches rivers, lakes and city names separately. A short delay skips intermediate views during a drag. Missing tiles leave the base map and visitor markers usable.

The renderer reuses up to 12 regional data tiles and six high-resolution terrain images, keeping all visible tiles if a view needs more. It releases the least recently used offscreen resources first. Versioned geographic files use the browser's HTTP cache. The visitor SVG follows its normal refresh policy so daily updates remain independent.

To rebuild the geographic tiles after updating `assets/visitor-map/regions.json`, run `python .github/visitor-map/tile_regions.py` from the repository root. Set `tileFolder` in `assets/js/visitor-map.js` to the generated folder name with a trailing slash. Publish the folder and script together. The folder name includes a digest of the tile contents. The interactive map reads the generated tiles. The original regional dataset remains available for rebuilds and older clients. No third-party map key is required.

## Data sources

- [analytics2map](https://github.com/michaelsaxon/analytics2map) renders the SVG. [GeoNames](https://www.geonames.org/) provides city coordinates under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- [Natural Earth](https://www.naturalearthdata.com/) supplies 1:10 million [cultural features](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/) and [physical features](https://www.naturalearthdata.com/downloads/10m-physical-vectors/). Country labels and shared borders use the [China point of view](https://www.naturalearthdata.com/blog/admin-0-countries-point-of-views/) dataset (`admin_0_countries_chn`). Administrative boundaries use the corresponding attributes and outline. Simplified boundaries and place names are for regional reference.
- Terrain shading and bathymetry use the 2 arc-minute [GMT Earth Relief](https://www.generic-mapping-tools.org/remote-datasets/earth-relief.html) grid derived from SRTM15+ V2.7 ([Tozer et al., 2019](https://doi.org/10.1029/2019EA000658)). Land colors reflect broad patterns in the [Köppen-Geiger climate classification](https://koeppen-geiger.vu-wien.ac.at/present.htm) ([Kottek et al., 2006](https://doi.org/10.1127/0941-2948/2006/0130)).
