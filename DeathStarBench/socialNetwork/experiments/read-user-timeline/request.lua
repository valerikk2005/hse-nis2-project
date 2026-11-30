local threads = {}

function setup(thread)
    table.insert(threads, thread)
end

function init(args)
    http_200 = 0
    http_other = 0
end

function response(status, headers, body)
    if status == 200 then
        http_200 = http_200 + 1
    else
        http_other = http_other + 1
    end
end

function done(summary, latency, requests)
    local ok = 0
    local other = 0
    for _, thread in ipairs(threads) do
        ok = ok + thread:get("http_200")
        other = other + thread:get("http_other")
    end
    local e = summary.errors
    io.write(string.format(
        'RESULT {"duration_us":%.0f,"completed":%d,"http_200":%d,"http_other":%d,"p50_us":%d,"p95_us":%d,"p99_us":%d,"connect_errors":%d,"read_errors":%d,"write_errors":%d,"timeout_events":%d}\n',
        summary.duration, summary.requests, ok, other,
        latency:percentile(50), latency:percentile(95), latency:percentile(99),
        e.connect, e.read, e.write, e.timeout))
end
