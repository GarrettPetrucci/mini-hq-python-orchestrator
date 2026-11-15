# Third-party dependencies

The repository vendors no dependency source, wheels, interpreter, system fonts
or compiled libraries. `requirements.txt` pins the two pip dependencies below.
Their installed notices were inspected during the November 15, 2026 review;
Mini HQ's MIT license does not replace them.

| Dependency | Observed license / packaging boundary |
| --- | --- |
| Pillow 11.3.0 | MIT-CMU / HPND-style PIL/Pillow permission notice. Installed wheel LICENSE also retains notices for its bundled native libraries. Install the official package with its notices; no wheel/library is copied here. [Versioned upstream license](https://github.com/python-pillow/Pillow/blob/11.3.0/LICENSE) |
| tzdata 2025.2 | Apache-2.0 package license; IANA time-zone data has its upstream licensing. No time-zone database is copied into this repository. [Versioned upstream notice](https://github.com/python/tzdata/blob/2025.2/LICENSE) |
| Python / Tkinter / SQLite / Windows APIs | Runtime/platform components installed separately under their respective terms; no interpreter, Tcl/Tk, SQLite binary, Windows component or font is redistributed. |

The installed dependency notices permit ordinary use subject to their stated
conditions; no concrete dependency restriction blocking this source portfolio
was identified. If a later release bundles dependencies, preserve their full
notices and review that new distribution separately.
