select site, cast(month as date) as month, sensors, users, data_gb, region, cast(onboard_date as date) as onboard_date
from {{ bronze('site_features') }}
