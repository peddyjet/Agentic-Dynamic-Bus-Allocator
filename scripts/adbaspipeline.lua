-- From nothing but operators, dates, seeds and a .oa.csv file, create every .adbas2 file of a target operator
local context = "" -- Type of context (--operators, --target, --dates, --seeds, --oa-csv, --out, --max-distance)
local values = { operators = {}, target = {}, dates = {}, seeds = {}, ["oa-csv"] = {}, out = {}, 
    ["max-distance"] = {} }
local script_dir = arg[0]:match("^(.*[/\\])") or "./" -- Folder this script is in

local usage = "Usage: lua adbaspipeline.lua --operators op1 op2 ... --target op --dates date1 date2 ... " ..
    "--seeds first last --oa-csv path_to_oa_csv --out output_directory " ..
    "[--max-distance miles]\n" ..
    "--operators are the other environments used to compute the target's demand (the target may be listed too).\n" ..
    "Each date gets the folder output_directory/D-M. Caches which are already there are not fetched again."

for _, v in ipairs(arg) do
    if v == "--help" or v == "-h" then
        print(usage)
        os.exit(0)
    elseif v:match("^%-%-") then
        context = v:sub(3)
        if not values[context] then
            print("Error: Unrecognized argument '" .. v .. "'.")
            os.exit(1)
        end
    elseif values[context] then
        table.insert(values[context], v)
    else
        print("Warning: Unrecognized argument '" .. v .. "' without a context. Ignoring.")
    end
end

local function fail(message)
    print("Error: " .. message .. " Please use --help for help on how to use this script.")
    os.exit(1)
end

local target, seeds, oacsv, out = values.target[1], values.seeds, values["oa-csv"][1], values.out[1]
if #values.target ~= 1 then
    fail("Give exactly one --target operator.")
elseif #values.operators == 0 then
    fail("No --operators specified.")
elseif #values.dates == 0 then
    fail("No --dates specified.")
elseif #seeds ~= 2 or not (seeds[1]:match("^%d+$") and seeds[2]:match("^%d+$"))
    or tonumber(seeds[1]) > tonumber(seeds[2]) then
    fail("--seeds takes the first and last seed, as two whole numbers in order.")
elseif not oacsv then
    fail("No --oa-csv file specified.")
elseif not out then
    fail("No --out directory specified.")
end

-- Only recorded trips are used, so every date has to be in the past
for _, date in ipairs(values.dates) do
    if not date:match("^%d%d%d%d%-%d%d%-%d%d$") then
        fail("'" .. date .. "' is not a YYYY-MM-DD date.")
    elseif date >= os.date("%Y-%m-%d") then
        fail(date .. " is not in the past, so it has no recorded trips.")
    end
end

local windows = package.config:sub(1, 1) == "\\"

local function native(path)
    return windows and (path:gsub("/", "\\")) or path
end

local function exists(path)
    local file = io.open(path, "rb")
    if file then
        file:close()
    end
    return file ~= nil
end

local function make_directory(path)
    if windows then
        os.execute(string.format('if not exist "%s\\" mkdir "%s"', native(path), native(path)))
    else
        os.execute(string.format('mkdir -p "%s"', path))
    end
end

local function run(command)
    print("Executing command: " .. command)
    io.stdout:flush() -- Otherwise the line can appear after the command's own output
    if windows and command:sub(1, 1) == '"' then
        command = '"' .. command .. '"' -- CMD strips the outermost quotes of a command which starts with one
    end
    local status = os.execute(command)
    return status == true or status == 0 -- Lua 5.1 returns the exit code, later versions return true
end

local function quoted(list)
    return '"' .. table.concat(list, '" "') .. '"'
end

-- Run one of the other scripts with the same Lua as this one
local function run_script(name, arguments)
    return run(string.format('"%s" "%s%s" %s', arg[-1] or "lua", script_dir, name, arguments))
end

-- The target and then each other operator, without repeats
local operators, seen = {}, {}
table.insert(values.operators, 1, target)
for _, operator in ipairs(values.operators) do
    if not seen[operator:upper()] then
        seen[operator:upper()] = true
        table.insert(operators, operator)
    end
end
if #operators < 2 then
    fail("--operators needs at least one operator besides the target.")
end

out = out:gsub("([^:/\\])[/\\]+$", "%1") -- A trailing backslash would escape the closing quote

-- Every step for one date. Returns what went wrong, if anything did
local function build(date)
    local year, month, day = date:match("^(%d+)-(%d+)-(%d+)$")
    local folder = string.format("%s/%d-%d", out, tonumber(day), tonumber(month))
    make_directory(folder)

    local caches, others = {}, {}
    for _, operator in ipairs(operators) do
        local cache = string.format("%s/%s_%s%s%s.adbas", folder, operator, year, month, day)
        if not exists(cache) then
            local command = string.format('python "%s../main.py" cache --operator "%s" --date "%s" --save-cache "%s"',
                script_dir, operator, date, folder)
            if not run(command) or not exists(cache) then
                return "no cache for " .. operator
            end
        end
        table.insert(caches, cache)
        if operator ~= target then
            table.insert(others, cache)
        end
    end

    local mapping = string.format('--files %s --oa-csv "%s"', quoted(caches), oacsv)
    if values["max-distance"][1] then
        mapping = mapping .. string.format(' --max-distance "%s"', values["max-distance"][1])
    end
    if not run_script("manymapoa.lua", mapping .. string.format(' --out "%s/adbas-oa"', folder)) then
        return "map-oa failed"
    end
    if not run_script("manymapoa.lua", mapping .. string.format(' --invert-polarity --out "%s/oa-adbas"', folder)) then
        return "inverted map-oa failed"
    end

    local target_cache = caches[1]
    if not run_script("manystopdemand.lua", string.format(
            '--targets "%s" --others %s --oa-dir "%s/oa-adbas" --out "%s/adbas-demand"',
            target_cache, quoted(others), folder, folder)) then
        return "stop-demand failed"
    end

    local simulation = string.format(
        '--targets "%s" --demand-dir "%s/adbas-demand" --adbas-oa-dir "%s/adbas-oa" --seeds %s %s ' ..
        '--out "%s/adbas-simulation"', target_cache, folder, folder, seeds[1], seeds[2], folder)
    if not run_script("manysimulation.lua", simulation) then
        return "simulation failed"
    end

    -- One seed at a time, so that files left over from another range are not bundled
    local files = {}
    for seed = tonumber(seeds[1]), tonumber(seeds[2]) do
        table.insert(files, string.format("%s/adbas-simulation/%s_%s%s%s_seed%d.adbas-simulation.json",
            folder, target, year, month, day, seed))
        -- In batches, as CMD limits how long a command can be
        if #files == 20 or seed == tonumber(seeds[2]) then
            if not run_script("manyadbas2.lua", string.format('--simulations %s --caches "%s" --out "%s/adbas2"',
                    quoted(files), folder, folder)) then
                return "adbas2 failed"
            end
            files = {}
        end
    end
end

local failures = {}
for _, date in ipairs(values.dates) do
    local problem = build(date)
    if problem then
        table.insert(failures, date .. " (" .. problem .. ")")
    end
end

if #failures > 0 then
    print("Could not finish:")
    for _, failure in ipairs(failures) do
        print("  " .. failure)
    end
    os.exit(1)
end
