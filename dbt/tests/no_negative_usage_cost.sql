-- Usage rows must never carry a negative cost; only credits may.
select * from {{ ref('stg_focus_costs') }}
where charge_category = 'Usage' and billed_cost < 0
