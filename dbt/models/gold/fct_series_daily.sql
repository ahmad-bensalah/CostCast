-- The forecasting series: one row per tagged site / env / team and day, zero-filled
-- from the first day the series has cost.
with daily as (
    select day, site, env, team, sum(cost) as cost
    from {{ ref('fct_daily_cost') }}
    where site <> 'untagged'
    group by all
),
bounds as (
    select site, env, team, min(day) as first_day from daily group by all
),
last_day as (select max(day) as d from daily),
grid as (
    select b.site, b.env, b.team, cast(g.day as date) as day
    from bounds b, last_day l, generate_series(b.first_day, l.d, interval 1 day) as g(day)
)
select
    g.site || '/' || g.env || '/' || g.team as series_id,
    g.site, g.env, g.team, g.day,
    coalesce(d.cost, 0)                    as cost
from grid g
left join daily d using (site, env, team, day)
