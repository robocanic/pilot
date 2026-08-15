local new_key = KEYS[1]
local old_key = KEYS[2]
local user_id = ARGV[1]
local idle_ms = tonumber(ARGV[2])
local absolute_ms = tonumber(ARGV[3])

if redis.call('EXISTS', new_key) == 1 then
  return {'collision'}
end

local time = redis.call('TIME')
local now_ms = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local absolute_expires_at_ms = now_ms + absolute_ms
local ttl_ms = math.min(idle_ms, absolute_expires_at_ms - now_ms)
if ttl_ms <= 0 then
  return {'expired'}
end

redis.call(
  'HSET', new_key,
  'schema_version', '1',
  'user_id', user_id,
  'created_at_ms', tostring(now_ms),
  'last_seen_at_ms', tostring(now_ms),
  'absolute_expires_at_ms', tostring(absolute_expires_at_ms)
)
if redis.call('PEXPIRE', new_key, ttl_ms) ~= 1 then
  redis.call('DEL', new_key)
  return redis.error_reply('session expiry could not be set')
end
if old_key ~= '' and old_key ~= new_key then
  redis.call('DEL', old_key)
end
return {'created', tostring(ttl_ms)}
