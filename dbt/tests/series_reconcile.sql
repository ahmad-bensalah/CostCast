-- The tagged series plus the untagged bucket must add up to the silver total (to the cent).
with s as (select sum(billed_cost) as t from {{ ref('stg_focus_costs') }}),
     g as (select sum(cost) as t from {{ ref('fct_daily_cost') }})
select * from s, g where abs(s.t - g.t) > 0.01
