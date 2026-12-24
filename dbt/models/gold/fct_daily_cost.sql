-- Daily cost per site / env / team / service / usage type / resource.
-- Rows without full tags keep their cost under 'untagged' so totals still reconcile.
select
    day,
    coalesce(case when fully_tagged then tag_site end, 'untagged') as site,
    coalesce(case when fully_tagged then tag_env end, 'untagged')  as env,
    coalesce(case when fully_tagged then tag_team end, 'untagged') as team,
    service,
    usage_type,
    resource_id,
    commitment,
    sum(billed_cost)                                              as cost,
    sum(quantity)                                                 as quantity
from {{ ref('stg_focus_costs') }}
group by all
