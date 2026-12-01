local requests = {}
local index = 0

function init()
    for user in string.gmatch(assert(os.getenv("KT2_FOLLOWERS")), "%d+") do
        local path = "/wrk2-api/home-timeline/read?user_id=" .. user .. "&start=0&stop=10"
        requests[#requests + 1] = wrk.format("GET", path)
    end
    assert(#requests > 0)
end

function request()
    index = index % #requests + 1
    return requests[index]
end
