# Ekin va suv bo‘yicha dastlabki baholash

Xarita viloyatlar bo‘yicha 2024-yildagi ekin hosili va sug‘oriladigan ekin maydonini ko‘rsatadi. Baholash tanlangan uchastkaga tegishli dalillarga tayanadi. O‘lchovlar bo‘lmasa, xaritada «Dalil yetarli emas» holati ko‘rsatiladi.

## Uchastkani tekshirish

| Mezon | Talab qilinadigan dalillar |
| --- | --- |
| Iqlim | Mahalliy stansiyaning ko‘p yillik harorati va yog‘ini, sovuq xavfi, vegetatsiya davri va navga xos talablar. Olma uchun qishki sovuq davri hamda gullash paytidagi sovuq muhim. |
| Tuproq | Ildiz qatlamining chuqurligi, mexanik tarkibi, drenaj va laboratoriyada aniqlangan ECe. Bug‘doyning unib chiqish paytidagi chidamliligi yetilgan ekinnikidan farq qiladi. |
| Suv | Mavsumiy suv ajratmasi, suv yetkazish barqarorligi, suv sifati va quruq yildagi suv balansi. Lalmi ekin uchun samarali yog‘in va tuproq namligini hisobga oling. |
| Yer va relyef | Yerdan mavjud foydalanish, ekishga ruxsat etilgan maydon, nishablik, eroziya, sovuq havo to‘planishi va tabiiy hududlarni muhofaza qilish talablari. |

Tasdiqlangan asosiy cheklov **qizil** holatni beradi. Asosiy cheklov qayd etilmagan va kamida bir mezon bo‘yicha dalil yetishmasa, holat **kulrang** bo‘ladi. To‘rtta mezon baholanganida, qo‘shimcha chora talab etilsa **sariq**, hammasi mos kelsa **yashil** ishlatiladi. Rang baholangan uchastka yoki foydalanuvchi ssenariysiga tegishli. Dalillarni [FAO yer baholash qo‘llanmasi](https://www.fao.org/land-water/land/land-governance-and-planning/land-resources-planning-toolbox/detail/land-evaluation-for-irrigated-agriculture/en) hamda [agrosanoat agentligining hududiy qo‘llanmalari](https://gov.uz/oz/agrosanoat/pages/bog-lar-va-tokzorlarni-barpo-qilish-tavsiyanomalar) asosida tekshiring.

FAO tavsifida cho‘l mintaqasida yillik yog‘in 100–250 mm, adir mintaqasida 200–545 mm. Ushbu diapazonlar tabiiy mintaqa tavsifidir. Mahalliy suv hisobida mavsumiy samarali yog‘in olinadi. Cho‘lda suv, sho‘rlanish, drenaj va shamol eroziyasini tekshiring. Adirda nishablik, yuvilish, ildiz qatlami chuqurligi va quruq mavsumdagi suv ta’minotini tekshiring. [FAO tabiiy mintaqalar tavsifi](https://www.fao.org/4/y8344e/y8344e0i.htm)

NDVI tanlangan sana yoki davrda yashil o‘simlik qoplamasini kuzatish uchun ishlatiladi. Past qiymat tabiiy cho‘l, shudgor, hosil yig‘imidan keyingi maydon yoki boshqa qoplamaga tegishli bo‘lishi mumkin. NDVI baholash rangiga kiritilmaydi. [NASA NDVI usuli](https://science.nasa.gov/earth/earth-observatory/measuring-vegetation-ndvi-evi/)

## Suv balansi

O‘sish bosqichlari bo‘yicha mahalliy `ET₀` va mos `Kc` qiymatlarini qo‘llang. `ETc = Kc × ET₀`. Daladagi sof sug‘orish ehtiyojini baholashda samarali yog‘in va ildiz qatlamidagi sarflanishi mumkin bo‘lgan namlikni `ETc` dan ayiring. Suv olish hajmini hisoblashda sug‘orish va yetkazib berish samaradorligi, sho‘r yuvish ehtiyoji hamda ekish maydonini hisobga oling. Bir gektarda 1 mm suv 10 m³ ga teng. Mavsumiy suv ajratmasi va qurg‘oqchil yil ssenariysi bilan solishtiring. [FAO 56, ekin evapotranspiratsiyasi](https://www.fao.org/4/X0490E/x0490e0b.htm) · [O‘zbekistonda suv xavfsizligi bahosi](https://documents.worldbank.org/en/publication/documents-reports/documentdetail/099062424121035288)

## Olma misoli

Qishloq xo‘jaligi vazirligining 2024-yilgi Davlat reyestri **Afrosiabi** navini Andijon, Samarqand va Surxondaryo viloyatlarida, **M-IX payvandtagidagi Gala** navini Samarqand viloyatida ekishga tavsiya etilgan navlar qatorida ko‘rsatadi. Bu tavsiyalar nav tanlashga yordam beradi. Uchastka tuprog‘i, gullash davridagi sovuq xavfi va sug‘orish suvi joyida tekshiriladi. [Afrosiabi, 60-bet](https://api-portal.gov.uz/uploads/32a7fedc-96b6-370b-2536-0778ca7e5b0d_media_.pdf#page=60) · [M-IX payvandtagidagi Gala, 68-bet](https://api-portal.gov.uz/uploads/32a7fedc-96b6-370b-2536-0778ca7e5b0d_media_.pdf#page=68) · [Hudud kodlari, 98-bet](https://api-portal.gov.uz/uploads/32a7fedc-96b6-370b-2536-0778ca7e5b0d_media_.pdf#page=98)

Iqlimiy suv tanqisligi qatlami TerraClimate v1.1 modelining 2018–2025-yillardagi aprel–sentabr ko‘rsatkichlariga tayanadi. Har yili olti oylik yig‘indi olinadi, so‘ng sakkiz yil bo‘yicha o‘rtachasi hisoblanadi. Kataklar etalon evapotranspiratsiya bilan modellashtirilgan haqiqiy evapotranspiratsiya farqini millimetrda ko‘rsatadi. Ranglar O‘zbekiston kataklari bo‘yicha nisbiy darajani beradi. Olma uchun sug‘orish hajmini hisoblashda nav, yosh, tuproq va haqiqiy suv ta’minoti bo‘yicha mahalliy dalillar qo‘llanadi. [TerraClimate v1.1](https://www.climatologylab.org/terraclimate.html)

## Evidence and implementation

`web/data/crops.json` records 2024 observations for Uzbekistan’s 14 first-level divisions. The crop totals come from the National Statistics Committee’s SIAT tables for [apple](https://siat.stat.uz/data/344/?lang=en), [grape](https://siat.stat.uz/data/412/?lang=en), [wheat](https://siat.stat.uz/data/1458/?lang=en), and [sorghum](https://siat.stat.uz/data/285/?lang=en). Production is in thousands of metric tonnes and covers all farm categories. The wheat series includes all wheat. [Irrigated sown area](https://siat.stat.uz/data/2760/?lang=en) is in hectares. These observations describe past regional farming activity. Water availability, seasonal water allocation, orchard acreage, and parcel suitability require separate evidence. Tables consulted 5 December 2026. SIAT attributes the data to Uzbekistan’s national statistical authority and lists a CC BY 4.0 license.

The four screening factors are climate, soil, water, and terrain with existing land use. Site inputs use `yes`, `conditional`, `no`, or `unknown`. Any confirmed `no` gives red. Otherwise a missing or unrecognized factor gives gray. Four assessed factors with at least one `conditional` give yellow. Four `yes` values give green. The screening code receives these evidence-based answers, with no numeric thresholds assigned to satellite observations or regional production. This is a project screening rule informed by the FAO matching method. [FAO land evaluation](https://www.fao.org/land-water/land/land-governance-and-planning/land-resources-planning-toolbox/detail/land-evaluation-for-irrigated-agriculture/en)

The water coefficients are dimensionless FAO table 12 references for the stated crop and ground-cover conditions. For a site estimate, calculate crop evapotranspiration by growth stage, account for effective rainfall and available soil-water storage, and compare the gross requirement with reliable water allocations in a dry year. FAO’s indicative wheat and sorghum ET ranges cover the total growing period. [FAO 56 coefficients](https://www.fao.org/4/X0490E/x0490e0b.htm) · [FAO indicative crop water needs](https://www.fao.org/4/s2022e/s2022e07.htm)

The salinity benchmarks describe the onset of yield effects in root-zone saturated soil extract (`ECe`, dS/m). FAO gives a sensitivity category for apple. The numeric benchmarks represent general crop response and may vary with cultivar, rootstock, growth stage, irrigation-water quality, and drainage. Check the seedbed separately for wheat and review crop-specific soil and water analyses before assigning a local answer. [FAO 29 salinity tables](https://www.fao.org/4/T0234E/T0234E03.htm) · [Uzbekistan’s regional orchard and vineyard guides](https://gov.uz/en/agrosanoat/pages/bog-lar-va-tokzorlarni-barpo-qilish-tavsiyanomalar)

## Climatic water deficit data

The climate context layer uses native monthly `def` from the historical TerraClimate v1.1 record at 1/30° grid spacing. It requires all 48 monthly values per cell and preserves missing values in the browser grid and GeoTIFF. Region summaries are area-weighted by latitude and use cell centers. The three colors follow the national cell-value thirds, with thresholds shown in millimeters. The browser display is projected to Web Mercator, and the data GeoTIFF remains at native resolution and coordinates. The original source uses CC BY 4.0. [Climatology Lab](https://www.climatologylab.org/terraclimate.html) · [TerraClimate data license](https://creativecommons.org/licenses/by/4.0/)

Rebuild the climate artifacts from the Uzbekistan-only NCSS subsets with the following command.

```sh
uv run --with numpy --with netCDF4 --with rasterio --with pillow python scripts/crop_climate.py --cache-dir /tmp/uzspace-terraclimate-def-uz
```

## Modeled crop zones and water limits

The Uzbek crop-zone bundle uses FAO/IIASA GAEZ v5 high-input wheat and grain sorghum scenarios with AgERA5 climate for 2001–2020. It preserves the source's 5 arc-minute grid and classes, clipped to Uzbekistan. The combined wheat products include several modeled wheat types. The browser can compare the rainfed and irrigated suitability, modeled output density in kilograms of dry matter per hectare of the entire grid cell, and irrigated net requirement in millimeters per crop cycle. The source scenarios assume the specified management and water supply. Farm decisions also require site conditions and actual water allocation. [FAO GAEZ Module V](https://github.com/un-fao/gaezv5/wiki/07.-Module-V-(Integration-of-climatic-and-edaphic-evaluation))

The budget view uses the same cell's irrigated suitability, output density, and net water requirement. Green meets both inputs, yellow exceeds the water limit, and red falls below the output threshold or is unsuitable according to the source. Water and missing cells are omitted. An example limit of 350 mm and an output target of 3,000 kg dry matter per hectare of grid cell select 1,517 wheat cells and 523 sorghum cells from these specific modeled scenarios. These thresholds demonstrate the controls.

The site comparison includes irrigated crops in GAEZ classes 1–5, from very high to moderate, and sorts by net irrigation per crop cycle. Source output units are retained for each crop. Rebuild the lightweight row index after updating crop maps with `python3 scripts/crop_site_index.py`.

The orchard map shows the regions recommended for named cultivars in the 2024 State Register. Afrosiabi appears for Andijon, Samarqand, and Surxondaryo. Gala on M-IX appears for Samarqand. The local evidence panel can be used alongside the register and climate layers. [2024 State Register, pages 60 and 68](https://api-portal.gov.uz/uploads/32a7fedc-96b6-370b-2536-0778ca7e5b0d_media_.pdf#page=60)

## Bo‘stonliq seasonal crop activity

Open **Crop screening → Crop activity · Bo‘stonliq** to view the last complete April–September season. An ESA WorldCover 2021 cropland mask limits the screen to mapped cropland. The script queries the public Earth Search Sentinel-2 L2A catalog and selects up to three distinct low-cloud dates per tile and month. It uses the 20 m red and near-infrared overviews and takes an NDVI median across valid dates in April–May, June–July and August–September on a 30 m grid. A pixel requires at least two clear dates per period. The release manifest lists the contributing dates and scene IDs.

Green indicates a seasonal signal with peak NDVI at least 0.45 and a range of at least 0.18 across the three period medians. Yellow indicates sufficient observations with a signal below either threshold. Gray indicates insufficient observations for one or more periods. These are screening thresholds without field validation. Yellow can include steady vegetation or crops whose changes occurred between selected dates. The fixed reference mask limits coverage of cropland added after 2021. [ESA WorldCover](https://esa-worldcover.org/en/data-access) · [Earth Search Sentinel-2 L2A](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a)

Run `python -m scripts.crop_activity` from the project root in the raster environment. The deployment refresh script checks for a newer complete season and runs the calculation when eligible, starting October 7 to allow for catalog ingestion. The versioned GeoTIFF and preview are published before their manifest. Use `deploy/refresh-crop-activity.sh --force` to rerun a finished season.
