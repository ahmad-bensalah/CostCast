-- Typed, deduplicated FOCUS rows with tags normalised to site / env / team.
-- Re-delivered export rows share x_RowId; the first one is kept.
with raw as (
    select *, row_number() over (partition by x_RowId order by ChargePeriodStart) as rn
    from {{ bronze('focus_costs') }}
),
typed as (
    select
        cast(ChargePeriodStart as date)                     as day,
        BillingCurrency                                     as currency,
        ChargeCategory                                      as charge_category,
        cast(BilledCost as double)                          as billed_cost,
        cast(EffectiveCost as double)                       as effective_cost,
        cast(ListCost as double)                            as list_cost,
        cast(ConsumedQuantity as double)                    as quantity,
        ConsumedUnit                                        as unit,
        CommitmentDiscountType                              as commitment,
        ServiceName                                         as service,
        ServiceCategory                                     as service_category,
        x_SkuMeterCategory                                  as meter_category,
        x_SkuMeterName                                      as usage_type,
        ResourceId                                          as resource_id,
        ResourceName                                        as resource_name,
        ResourceType                                        as resource_type,
        RegionName                                          as region,
        SubAccountName                                      as subscription,
        Tags                                                as tags_raw,
        lower(coalesce(json_extract_string(Tags, '$.site'), json_extract_string(Tags, '$.Site'),
                       json_extract_string(Tags, '$.customer_site')))              as tag_site,
        lower(coalesce(json_extract_string(Tags, '$.env'), json_extract_string(Tags, '$.Environment'),
                       json_extract_string(Tags, '$.environment')))                as tag_env_raw,
        lower(coalesce(json_extract_string(Tags, '$.team'), json_extract_string(Tags, '$.Team'),
                       json_extract_string(Tags, '$.owner_team')))                 as tag_team
    from raw
    where rn = 1
)
select
    * exclude (tag_env_raw),
    case tag_env_raw
        when 'production' then 'prod'
        when 'stg' then 'staging'
        when 'development' then 'dev'
        else tag_env_raw
    end as tag_env,
    (tag_site is not null and tag_env_raw is not null and tag_team is not null) as fully_tagged
from typed
