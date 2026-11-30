-- Text-only post for POST /wrk2-api/post/compose: 256 ASCII letters/digits, no media,
-- no URLs, no @mentions. The author is a user of the loaded social graph.
--
-- Environment (all optional):
--   seed         base seed; thread i uses seed + 1000 * i, so a run is repeatable   (101)
--   author_dist  "uniform" | "degree" (probability proportional to the follower count) (uniform)
--   graph_edges  edge list of the graph, used for "degree"                             (socfb-Reed98)
--   num_users    number of users, ids 0..num_users-1                                   (962)
--
-- Every request carries "X-Request-Id: <thread>-<seq>". The patched wrk2 logs the same
-- <thread>,<seq> for the request, nginx logs the header and tags its span with it, so one
-- request can be followed from the generator through the access log into its trace.

local seed = tonumber(os.getenv("seed")) or 101
local author_dist = os.getenv("author_dist") or "uniform"
local edges_path = os.getenv("graph_edges")
  or "/dsb/datasets/social-graph/socfb-Reed98/socfb-Reed98.edges"
local num_users = tonumber(os.getenv("num_users")) or 962

-- setup() runs in the main Lua state once per thread, in thread-id order.
local next_tid = 0
function setup(thread)
  thread:set("tid", next_tid)
  next_tid = next_tid + 1
end

local charset = "qwertyuiopasdfghjklzxcvbnmQWERTYUIOPASDFGHJKLZXCVBNM1234567890"
local cumulative, total_weight

local function load_degrees()
  local deg = {}
  for i = 0, num_users - 1 do deg[i] = 0 end
  for line in io.lines(edges_path) do
    local a, b = line:match("^(%d+)%s+(%d+)")
    if a then
      a, b = tonumber(a), tonumber(b)
      deg[a] = deg[a] + 1
      deg[b] = deg[b] + 1
    end
  end
  cumulative, total_weight = {}, 0
  for i = 0, num_users - 1 do
    total_weight = total_weight + deg[i]
    cumulative[i] = total_weight
  end
end

local function pick_author()
  if author_dist ~= "degree" then
    return math.random(0, num_users - 1)
  end
  local r = math.random() * total_weight
  local lo, hi = 0, num_users - 1
  while lo < hi do
    local mid = math.floor((lo + hi) / 2)
    if cumulative[mid] < r then lo = mid + 1 else hi = mid end
  end
  return lo
end

-- init() runs in each thread's own Lua state after setup().
function init(args)
  math.randomseed(seed + 1000 * (tid or 0))
  math.random(); math.random(); math.random()
  if author_dist == "degree" then load_degrees() end
  seq = 0
end

local function random_text(n)
  local t = {}
  for i = 1, n do
    local k = math.random(1, #charset)
    t[i] = charset:sub(k, k)
  end
  return table.concat(t)
end

request = function()
  local user_id = pick_author()
  local body = "username=username_" .. user_id .. "&user_id=" .. user_id ..
      "&text=" .. random_text(256) .. "&post_type=0"  -- no media_ids: nginx passes empty lists
  local headers = {}
  headers["Content-Type"] = "application/x-www-form-urlencoded"
  headers["X-Request-Id"] = tostring(tid or 0) .. "-" .. tostring(seq)
  seq = seq + 1
  return wrk.format("POST", "/wrk2-api/post/compose", headers, body)
end
