-- Resources with untagged cost, largest first.
select resource_id, resource_name, service, subscription,
       min(day) as first_day, max(day) as last_day, sum(billed_cost) as untagged_cost
from {{ ref('stg_focus_costs') }}
where charge_category = 'Usage' and not fully_tagged
group by all
order by untagged_cost desc
