# WHO/Europe Data Warehouse

The [WHO/Europe Data Warehouse](https://gateway.euro.who.int) is the public API behind the European Health for All database (HFA) and the European mortality database (HFA-MDB) of the WHO Regional Office for Europe. It holds 2,668 measures in 22 data sets (2026-12-20) for the 53 countries of the WHO European Region, among them the five Central Asian countries and the South Caucasus. Most series are data that the countries report themselves. The five tools read the API at `https://dw.euro.who.int/api/v5`. No key is needed. For modelled estimates and countries outside the Region use the `WHOGHO_*` tools.

| Tool | Use it to |
|---|---|
| `WHOEurope_list_datasets` | List the data sets with their codes and update dates. |
| `WHOEurope_search_measures` | Find a measure by words of its name or by code, in all data sets or in one (`data_set="HFAMDB"`). |
| `WHOEurope_get_measure_metadata` | Read a measure's unit, WHO/Europe's notes, its dimensions and the countries with data. |
| `WHOEurope_get_measure_data` | Read values by country, year and sex. |
| `WHOEurope_list_countries` | List countries and country groups, or the members of one group. |

```python
from tooluniverse import ToolUniverse

tu = ToolUniverse()
tu.load_tools(categories=["who_europe"])
deaths = tu.tools.WHOEurope_get_measure_data(
    measure_code="HFAMDB_136", countries="KGZ", years=2023, sex="ALL"
)
# registered deaths from cerebrovascular diseases in Kyrgyzstan, 2023
# deaths["data"][0]["value"] == 3523.0   (read on 2026-12-20)
```

`countries` takes ISO3 codes, names and group codes, as a list or a comma-separated string. A group code such as `CARINFONET` (Kazakhstan, Kyrgyzstan, Tajikistan, Turkmenistan and Uzbekistan) stands for its members. The filter is applied on the server. `years` takes a year, a range (`"2015-2023"`) or a list of both.

What the answers disclose:

- Rows are capped at `limit` (default 100, at most 1000). `metadata` has `total_available`, `truncated` and a `truncation_note`, as in the GHO tools. Page with `offset` and `metadata.next_offset`.
- `metadata.countries_without_data` lists the requested countries that returned nothing, and `metadata.years_with_data` gives the years found for each country. Both cover all matching rows, not only the page returned.
- A country or measure that was matched by anything other than its exact code or name is listed in `metadata.name_resolutions` with the record used. A name that fits several records returns an error with the candidates.
- WHO/Europe warns that mortality rates may be biased by under-registration of deaths, above all in Central Asia, the Caucasus and parts of the Balkans. The API attaches that note to some of its death rates only. The tools return it with every mortality measure in `metadata.caveats`, with `"added_by": "tool"`.
- An unfiltered answer of the API mixes country rows with WHO/Europe's averages for country groups (marked `MEASURE_TYPE` `AVG_PW`). The tool leaves the averages out and counts them in `metadata.group_average_rows_omitted`. With `include_group_averages=true` it returns them as rows with `country` null and `country_group` set: for every group when `countries` is left out, or for the groups named in `countries`, such as `WHO_EURO` for the WHO European Region.
- `metadata.source` has the request URL, the API version, the update date of the data, the retrieval time and links to WHO's terms.

Survey measures (unit `number of responses`) store the answer as a coded dimension, and `value` counts responses. Each row then carries the answer's label in `answer`. A country whose only answer is a non-answer, such as "Did not participate in survey", "No response" or "Unknown", counts as no data in `metadata.countries_without_data` and `metadata.years_with_data`, although its row is returned.

Twelve measures (ten in `H2020`, two in `ENHIS`) have no country dimension. They answer a request for a country with no rows and a note, and return their rows when `countries` is left out. Some surveys (`EHEALTH_SURVEY`, `MN_SURVEY`) have no year dimension, and some measures have no sex dimension. A filter on a dimension that a measure lacks returns an error that names it, except `sex="ALL"`, which is then ignored with a note.

The lists of data sets, measures and countries are kept in memory for an hour. Values are always read live, and no data ship with the package. WHO's terms apply to the data: see the [copyright page](https://www.who.int/about/policies/publishing/copyright) and the [terms for data sets](https://www.who.int/about/policies/publishing/data-policy/terms-and-conditions).

WHO's terms for data sets ask that the data be cited as WHO, the title of the data set (for example European mortality database), the year, the date of access and an acknowledgement of the countries that provided the data. `metadata.source.retrieved_at` gives the date of access and `metadata.measure.data_sets` the title.
