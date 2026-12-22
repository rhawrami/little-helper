# Expansion input inventory (2026-12-21)

Archived local raw files, checked at handoff. These are not benchmark results,
prepared fixtures or verified AI disclosures. Raw payloads are ignored by Git;
do not publish names, messages, or third-party personal information. File
modification times are acquisition-time proxies, not server timestamps.

## Real-world data snapshots

| File | Bytes | SHA-256 | Local file mtime (UTC) |
|---|---:|---|---|
| `earthquakes-2024-01.geojson` | 442145 | `53393eee351838f72cf57b2038a990d292eba5bb52a6537919e498920a949b7b` | 2026-12-21T22:11:26+00:00 |
| `wine-quality.zip` | 91353 | `3ed56667f4b828242bd732d7d1dd7f2861e54432239d7fa63877014cbb0304d4` | 2026-12-21T22:11:21+00:00 |

Directory: `data/benchmark-local/real-fixtures/2026-12-21/`.

- **Wine Quality:** [UCI record](https://archive.ics.uci.edu/dataset/186/wine+quality),
[DOI 10.24432/C56S3T](https://doi.org/10.24432/C56S3T);
download https://archive.ics.uci.edu/static/public/186/wine+quality.zip.
UCI lists CC BY 4.0. ZIP contains 1,599 red and 4,898 white observations;
11 physicochemical predictors and numeric quality score. Regression and
classification; label quality >= 7 for a binary sensitivity arm, fix
split and randomization in advance, group identical predictor rows before
splitting to avoid duplicate leakage, fit scaling only on training data.
Retain synthetic scale-controlled tests; this small dataset measures overhead.
- **Earthquake catalog:** [USGS catalog](https://earthquake.usgs.gov/earthquakes/search/),
[GeoJSON format](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php).
Acquisition URL:
`https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=2024-01-01&endtime=2024-02-01&minmagnitude=4.5&orderby=time-asc`.
623 features; count field matches. Use original UTF-8 bytes for decoder,
strict independently parsed semantic objects for encoder, separate feature
document/NDJSON arm; check output semantics and sizes. Freeze downloaded bytes,
not just query (historical earthquake records may be revised).
[USGS copyright policy](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits)
states USGS-produced data are public domain; review partner-origin credit/rights
before redistribution.
- **Deferred:** [UCI Covertype](https://archive.ics.uci.edu/dataset/31/covertype)
(CC BY 4.0, DOI 10.24432/C50K5N), large classification; and
[NYC TLC yellow taxi January 2024](https://www.nyc.gov/site/tlc/about/trip-record-data.page)
Parquet, data dictionary and terms review before redistribution. Plan
fixed schema, deterministic splits and transformations, verify hashes,
freeze inputs once. Do not retune dataset to observed speedups. No bulk
downloads or adapters done.

## PR detail metadata

Directory: `data/benchmark-local/pr-evidence/2026-12-21/`.
Public GitHub PR detail endpoint only; no commit-list/diff/comment acquisition.
The sample was chosen after investigating observed release mechanisms; it
is not a random sample or an AI adoption prevalence estimate.

| PR | Bytes | SHA-256 | Local file mtime (UTC) |
|---|---:|---|---|
| [pandas-dev/pandas#64347](https://github.com/pandas-dev/pandas/pull/64347) | 25530 | `9bf3c0b6b3ef882c465f253b878dd844eb7a8871529cb429b463e17096557f95` | 2026-12-21T22:11:21+00:00 |
| [pandas-dev/pandas#64515](https://github.com/pandas-dev/pandas/pull/64515) | 24486 | `e0b5eef4fb6d179751b81a99f9063a31276d124cb474cc3b9d9d55d8ce611362` | 2026-12-21T22:11:16+00:00 |
| [pandas-dev/pandas#65283](https://github.com/pandas-dev/pandas/pull/65283) | 29011 | `04b0beb4aec1498023de795dc34ac7a5e2d7d8523701995aa58e0425e11d4a0c` | 2026-12-21T22:11:01+00:00 |
| [pandas-dev/pandas#65347](https://github.com/pandas-dev/pandas/pull/65347) | 24820 | `08bfc208755a6dcc210cd5c82945e1a5f8ed77947fb157ec24af85f8e8b5c366` | 2026-12-21T22:11:12+00:00 |
| [pandas-dev/pandas#66274](https://github.com/pandas-dev/pandas/pull/66274) | 22913 | `da10689d686eca67a1cd024c554434620427e8d2e33b65b4bf6166f1fbec8014` | 2026-12-21T22:11:23+00:00 |
| [pandas-dev/pandas#68379](https://github.com/pandas-dev/pandas/pull/68379) | 23486 | `ae89da76572529c1c8a9372731260d2fa9114e1968b0dbb2ff12db1f0bdbb84d` | 2026-12-21T22:11:29+00:00 |
| [pandas-dev/pandas#68380](https://github.com/pandas-dev/pandas/pull/68380) | 23875 | `ad1c2a4bb633da116a2e82333502653ece5105d31ac2634884513db2486bc0c1` | 2026-12-21T22:11:31+00:00 |
| [pola-rs/polars#30414](https://github.com/pola-rs/polars/pull/30414) | 25393 | `fd365c637530ce7e464a0b44e4fed6157a13cada0d5180e1a7ad4f895333caa3` | 2026-12-21T22:11:44+00:00 |
| [pola-rs/polars#30597](https://github.com/pola-rs/polars/pull/30597) | 25278 | `15607c1e2d5b5449adaf66f75b1582815f3265c9abd1fbc528c9c91fa692a025` | 2026-12-21T22:11:41+00:00 |
| [pola-rs/polars#30626](https://github.com/pola-rs/polars/pull/30626) | 22933 | `69dc25d5bfd37924c1278bc3f70f79ba6e5d81d03e2e49709ff0dda0f473c1de` | 2026-12-21T22:11:38+00:00 |
| [pola-rs/polars#30639](https://github.com/pola-rs/polars/pull/30639) | 25294 | `d43f650c4ad36d4165157c02a9eab72cfa26c1a39e3ec338ed33db4f0b17ff02` | 2026-12-21T22:11:34+00:00 |

Raw acquisition endpoint for each row: `https://api.github.com/repos/{repo}/pulls/{number}`.
No attribution assessment has been performed. Follow the privacy, evidence
and comparison rules in [performance handoff](performance_handoff.md)
and [release mechanisms](dataframe_release_mechanisms.md).
