-- Monthly cost and size features per site, for the new-site estimate.
with cost as (
    select site, date_trunc('month', day) as month, sum(cost) as cost, count(distinct day) as days
    from {{ ref('fct_daily_cost') }}
    where site <> 'untagged'
    group by all
)
select f.site, f.month, f.sensors, f.users, f.data_gb, f.region, f.onboard_date, c.cost, c.days
from {{ ref('stg_site_features') }} f
join cost c on c.site = f.site and c.month = f.month
