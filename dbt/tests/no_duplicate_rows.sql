-- After dedup, one row per resource, day, usage type and charge category.
select resource_id, day, usage_type, charge_category, count(*) as n
from {{ ref('stg_focus_costs') }}
where resource_id is not null
group by all
having count(*) > 1
