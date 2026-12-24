-- Warns when a month falls below the tag coverage target.
{{ config(severity='warn') }}
select * from {{ ref('rpt_tag_coverage') }} where coverage < {{ var('min_tag_coverage') }}
