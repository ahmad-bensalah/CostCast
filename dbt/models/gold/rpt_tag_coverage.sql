-- Share of usage cost with site, env and team tags, per month.
select
    date_trunc('month', day)                                          as month,
    sum(billed_cost)                                                  as cost,
    sum(case when fully_tagged then billed_cost else 0 end)           as tagged_cost,
    sum(case when fully_tagged then billed_cost else 0 end) / sum(billed_cost) as coverage,
    sum(case when tag_site is not null then billed_cost else 0 end) / sum(billed_cost) as site_coverage,
    sum(case when tag_env is not null then billed_cost else 0 end) / sum(billed_cost)  as env_coverage,
    sum(case when tag_team is not null then billed_cost else 0 end) / sum(billed_cost) as team_coverage
from {{ ref('stg_focus_costs') }}
where charge_category = 'Usage'
group by all
order by month
