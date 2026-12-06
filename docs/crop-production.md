# Recorded 2024 crop harvest

The snapshot contains annual gross crop harvests from Uzbekistan’s National Statistics Committee for January–December 2024. “All farm categories” covers farms, dehkan and subsidiary farms, and agricultural organizations. Each source reports thousands of metric tonnes, so the data keeps the published values without further conversion or rounding. The regional key joins the 14 first-level MHOBT codes from the export to their ISO 3166-2 map codes. `UZ-TO` is Tashkent Region and `UZ-TK` is Tashkent City. [SIAT agricultural indicators](https://siat.stat.uz/data/?lang=en)

## Coverage and definitions

The crop lookup covers 20 of 25 GAEZ crop choices plus apple and grape, with 308 numeric records across 14 first-level divisions. Each record contains the official indicator code and links to the original Uzbek table and the structured source export. The separate `relatedIndicators` entry contains the 14 figures for SIAT’s dry-bean category. JSON `null` represents an unavailable source value. The selected 2024 rows contain no blank or suppressed cells. Published numeric zeros remain zero. Totals and subtotals may differ at published rounding precision.

- The SIAT **no‘xat** table gives 33.4 kt for 2024. The National Statistics Committee identifies that total as **chickpeas** and the Ministry’s 2024 State Register identifies no‘xot as *Cicer arietinum*. The snapshot assigns the series to chickpea. [Uzbek SIAT table](https://siat.stat.uz/data/311/) · [Statistics Committee release](https://stat.uz/en/press-center/news-of-committee/64456-zbekistonda-33-ming-tonnadan-zijod-n-khat-etishtirilgan-4) · [Ministry crop register, p. 20](https://api-portal.gov.uz/uploads/32a7fedc-96b6-370b-2536-0778ca7e5b0d_media_.pdf#page=20)
- The SIAT **loviya** series reports dry beans as a grain-legume category. Uzbek classification distinguishes the broad bean group from common bean (*Phaseolus vulgaris*). The broader series has its own entry. [SIAT dry-bean table](https://siat.stat.uz/data/312/) · [Uzbekistan trade classifier](https://uztradeinfo.uz/media/RCM%2065%2029.01.2018.pdf#page=13)
- **Raw cotton** is the gross farm harvest. GAEZ models attainable output in cotton lint. **Sugar beet** is the harvested crop in SIAT and GAEZ reports sugar output. Potato production is reported as harvested mass in SIAT. GAEZ’s potato output uses dry matter. [SIAT raw cotton](https://siat.stat.uz/data/2389/) · [SIAT sugar beet](https://siat.stat.uz/data/320/) · [SIAT potato](https://siat.stat.uz/data/323/) · [FAO GAEZ methodology](https://github.com/un-fao/gaezv5/wiki/04.-Module-II-(Biomass-and-yield-calculation))
- **Grain maize** and **sunflower for grain** match the corresponding SIAT production series. **Sholi** is paddy rice as harvested, with cultivation and irrigation systems aggregated in the reported values. [SIAT maize](https://siat.stat.uz/data/284/) · [SIAT sunflower](https://siat.stat.uz/data/1473/) · [SIAT paddy rice](https://siat.stat.uz/data/294/)
- **Apple** and **grape** retain their original SIAT sources and values. Each figure describes the reported harvest across cultivars in that division. [SIAT apple](https://siat.stat.uz/data/344/) · [SIAT grape](https://siat.stat.uz/data/412/)
- No exact 2024 all-farm ADM1 harvest series was verified for alfalfa, common bean, dry pea, soybean, or individual watermelon. The official tables for fodder crop area and the melons-and-watermelons group have broader scopes. [SIAT fodder crop area](https://siat.stat.uz/data/351/) · [SIAT food melons](https://siat.stat.uz/data/339/) · [National Statistics Committee SDG report, p. 16](https://nsdg.stat.uz/publication/2025/en.pdf#page=16)

## Regeneration

Run from the project root. The script requests the official structured exports and validates the indicator code, reporting scope, periodicity, units, and regional keys before writing the snapshot. A later run can reflect source revisions for 2024. The published tables are licensed CC BY 4.0. [SIAT data catalog](https://siat.stat.uz/data/?lang=en)

```sh
python3 scripts/crop_production.py
```
