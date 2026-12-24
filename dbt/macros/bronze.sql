{% macro bronze(name) -%}
  read_parquet('{{ var("bronze") }}/{{ name }}*.parquet', union_by_name=true)
{%- endmacro %}
