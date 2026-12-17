# Armored Core (PSX) Emblem Import/Export Tool

Import and export custom emblems on raw PlayStation memory cards (`.mcd` or
`.mcr`). The tool supports the US and Japanese releases of *Armored Core*,
*Project Phantasma*, and *Master of Arena*, plus the European PAL release of
*Armored Core* (`SCES-00842`).

| Raw Emblem | In Game |
|:---:|:---:|
| <img src="https://gitlab.com/l3ntil/ac1-emblem-tool/-/raw/main/assets/emblem.bmp" alt="Original 64x64 emblem" width="256"> | <img src="https://gitlab.com/l3ntil/ac1-emblem-tool/-/raw/main/assets/ingame.png" alt="Imported emblem in Armored Core" width="285"> |

## Install

Use Python 3.14 or newer.

```sh
python3 -m pip install ac1-emblem-tool
ac1-emblem-tool --help
```

## List banks and emblems

Run `list` to see all banks and their emblem slots:

```sh
ac1-emblem-tool list card.mcd
```

![Emblem bank with selection flags and previews](https://gitlab.com/l3ntil/ac1-emblem-tool/-/raw/main/assets/list-output.png)

## Edit an emblem

Use the bank's slot number for `--slot` and the row number for `--emblem`.
This example edits emblem 4 in slot 2.

```sh
ac1-emblem-tool export card.mcd emblem.bmp --slot 2 --emblem 4
```

Edit `emblem.bmp` at 64x64 pixels. Use `#FF80FE` for transparency.
Black stays visible. Save an uncompressed BMP, then import it into a new card.

```sh
ac1-emblem-tool import card.mcd emblem.bmp --slot 2 --emblem 4 -o edited.mcd
```

## License

[MIT License](https://gitlab.com/l3ntil/ac1-emblem/-/blob/main/LICENSE)
