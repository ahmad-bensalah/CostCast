select resource_id, cast(day as date) as day, cpu_avg, cpu_max from {{ bronze('utilisation') }}
