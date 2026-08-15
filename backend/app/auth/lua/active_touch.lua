local key = KEYS[1]
local idle_ms = tonumber(ARGV[1])
local write_interval_ms = tonumber(ARGV[2])
local values = redis.call('HGETALL', key)
if #values == 0 then
  return {'missing'}
end
if #values ~= 10 then
  redis.call('DEL', key)
  return {'corrupt'}
end

local fields = {}
for index = 1, #values, 2 do
  fields[values[index]] = values[index + 1]
end
local function canonical_positive(value)
  return value ~= nil and string.match(value, '^[1-9][0-9]*$') ~= nil
end
if fields['schema_version'] ~= '1'
  or not canonical_positive(fields['user_id'])
  or not canonical_positive(fields['created_at_ms'])
  or not canonical_positive(fields['last_seen_at_ms'])
  or not canonical_positive(fields['absolute_expires_at_ms']) then
  redis.call('DEL', key)
  return {'corrupt'}
end

local created = tonumber(fields['created_at_ms'])
local last_seen = tonumber(fields['last_seen_at_ms'])
local absolute = tonumber(fields['absolute_expires_at_ms'])
local time = redis.call('TIME')
local now_ms = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local current_ttl = redis.call('PTTL', key)
if created > last_seen or last_seen > now_ms or absolute <= created or current_ttl <= 0 then
  redis.call('DEL', key)
  return {'corrupt'}
end
if now_ms >= absolute then
  redis.call('DEL', key)
  return {'expired'}
end

local remaining = math.min(idle_ms, absolute - now_ms)
local updated = '0'
if now_ms - last_seen >= write_interval_ms then
  redis.call('HSET', key, 'last_seen_at_ms', tostring(now_ms))
  updated = '1'
end
if redis.call('PEXPIRE', key, remaining) ~= 1 then
  return {'missing'}
end
return {'valid', fields['user_id'], tostring(remaining), updated}
