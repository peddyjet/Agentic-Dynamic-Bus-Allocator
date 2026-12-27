-- Firstly, we need to parse the command line arguments
local context = "" -- Type of context (--operators, --dates, --files, --caches, --oa-csv, --out, --max-distance, --adbas)
local operators = {} -- List of operators to process
local dates = {}     -- List of dates to process
local files = {}     -- List of precomputed .adbas caches to process
local cachedir = "." -- Default directory holding the .adbas caches
local outdir = "."   -- Default output directory
local script_dir = arg[0]:match("^(.*[/\\])") or "./" -- Folder this script is in
local default_oacsv_location = script_dir .. "../example_data/Lincs-OA-Coords-Rurality-Population-Simplified.oa.csv"
local oacsv_location = default_oacsv_location -- Default location of the .oa.csv file
local default_adbas_location = script_dir .. "../main.py"
local adbas_location = default_adbas_location -- Default location of the adbas script
local invert_polarity = false -- One row per stop by default, one row per Output Area if inverted
local max_distance = nil      -- Left to config.yaml unless given

local usage = "Usage: lua manymapoa.lua (--files file1.adbas file2.adbas ... | " ..
    "--operators op1 op2 ... --dates date1 date2 ...) [--caches cache_directory] [--oa-csv path_to_oa_csv] [--out output_directory] [--invert-polarity] " ..
    "[--max-distance miles] [--adbas path_to_adbas_script]"

for _, v in ipairs(arg) do
    -- Check if the argument is a context flag
    if v == "--operators" then
        context = "operators"
    elseif v == "--dates" then
        context = "dates"
    elseif v == "--files" then
        context = "files"
    elseif v == "--caches" then
        context = "caches"
    elseif v == "--oa-csv" then
        context = "oa-csv"
    elseif v == "--out" then
        context = "out"
    elseif v == "--max-distance" then
        context = "max-distance"
    elseif v == "--adbas" then
        context = "adbas"
    elseif v == "--invert-polarity" then -- A switch, so it takes no value and leaves the context as it is
        invert_polarity = true
    elseif v == "--help" or v == "-h" then
        print(usage)
        os.exit(0)
    else -- Else if it is not a context flag, it must be a value for the current context
        if context == "operators" then
            table.insert(operators, v)
        elseif context == "dates" then
            table.insert(dates, v)
        elseif context == "files" then
            table.insert(files, v)
        elseif context == "caches" then
            if cachedir == "." then
                cachedir = v
            else
                print("Warning: Multiple cache directories specified. Using the first one: " .. cachedir)
            end
        elseif context == "oa-csv" then
            if oacsv_location == default_oacsv_location then
                oacsv_location = v
            else
                print("Warning: Multiple .oa.csv files specified. Using the first one: " .. oacsv_location)
            end
        elseif context == "out" then
            if outdir == "." then
                outdir = v
            else
                print("Warning: Multiple output directories specified. Using the first one: " .. outdir)
            end
        elseif context == "max-distance" then
            if max_distance == nil then
                max_distance = v
            else
                print("Warning: Multiple max distances specified. Using the first one: " .. max_distance)
            end
        elseif context == "adbas" then
            if adbas_location == default_adbas_location then
                adbas_location = v
            else
                print("Warning: Multiple adbas locations specified. Using the first one: " .. adbas_location)
            end
        else
            print("Warning: Unrecognized argument '" .. v .. "' without a context. Ignoring.")
        end
    end
end

-- Check if any operators/dates (or anything at all) was provided
if #arg == 0 then
    print("Error: No arguments provided. Please use --help for help on how to use this script.")
    os.exit(1)
elseif #files == 0 and #operators == 0 and #dates == 0 then
    print("Error: Nothing to map. Use --files, or --operators and --dates.")
    os.exit(1)
elseif #operators == 0 and #dates > 0 then
    print("Error: No operators specified. Use --operators followed by operator names.")
    os.exit(1)
elseif #dates == 0 and #operators > 0 then
    print("Error: No dates specified. Use --dates followed by date strings.")
    os.exit(1)
end

-- The dates are needed to find the caches, so they must be in the expected format
for _, date in ipairs(dates) do
    if not date:match("^%d%d%d%d%-%d%d%-%d%d$") then
        print("Error: '" .. date .. "' is not a YYYY-MM-DD date.")
        os.exit(1)
    end
end

-- Create the output directory if it does not exist yet
cachedir = cachedir:gsub("([^:/\\])[/\\]+$", "%1")
outdir = outdir:gsub("([^:/\\])[/\\]+$", "%1") -- A trailing backslash would escape the closing quote
if package.config:sub(1, 1) == "\\" then       -- Windows
    local windows_outdir = outdir:gsub("/", "\\")
    os.execute(string.format('if not exist "%s\\" mkdir "%s"', windows_outdir, windows_outdir))
else
    os.execute(string.format('mkdir -p "%s"', outdir))
end

-- Next, we can map the Output Areas of each operator and date, one by one.
local polarity_flag = invert_polarity and "--invert-polarity" or "--no-invert-polarity"
local failures = {} -- Anything which could not be mapped

local jobs = {} -- Each cache to map, with the operator and date it was created for

-- CMD does not expand wildcards such as caches\*.adbas, so that has to be done here
local function expand(path)
    if package.config:sub(1, 1) ~= "\\" or not path:match("[*?]") then
        return { path }
    end
    local folder = path:match("^(.*[/\\:])") or ""
    local matches = {}
    local listing = io.popen(string.format('dir /b /a-d "%s" 2>nul', (path:gsub("/", "\\"))))
    for name in listing:lines() do
        table.insert(matches, folder .. name)
    end
    listing:close()
    if #matches == 0 then
        table.insert(failures, path .. " (no files match)")
    end
    return matches
end

for _, pattern in ipairs(files) do
    for _, cache in ipairs(expand(pattern)) do
        -- The operator and date are read from the name, which must be as main.py saves it
        local operator, year, month, day = cache:match("([^/\\:]+)_(%d%d%d%d)(%d%d)(%d%d)%.adbas$")
        if operator then
            table.insert(jobs, { operator = operator, date = year .. "-" .. month .. "-" .. day, cache = cache })
        else
            table.insert(failures, cache .. " (not named OPERATOR_YYYYMMDD.adbas)")
        end
    end
end

for _, operator in ipairs(operators) do
    for _, date in ipairs(dates) do
        -- Caches are named as main.py saves them: OPERATOR_YYYYMMDD.adbas
        local cache = string.format("%s/%s_%s.adbas", cachedir, operator, (date:gsub("-", "")))
        table.insert(jobs, { operator = operator, date = date, cache = cache })
    end
end

for _, job in ipairs(jobs) do
    local operator, date, cache = job.operator, job.date, job.cache
    local file = io.open(cache, "rb")
    if file then
        file:close()
        local command = string.format(
            'python "%s" map-oa --operator "%s" --date "%s" --adbas "%s" --oa-csv "%s" --output-dir "%s" %s',
            adbas_location, operator, date, cache, oacsv_location, outdir, polarity_flag)
        if max_distance then
            command = command .. string.format(' --max-distance "%s"', max_distance)
        end
        print("Executing command: " .. command)
        io.stdout:flush() -- Otherwise the line can appear after the command's own output
        local status = os.execute(command)
        if status ~= true and status ~= 0 then -- Lua 5.1 returns the exit code, later versions return true
            table.insert(failures, operator .. " " .. date .. " (map-oa failed)")
        end
    else
        table.insert(failures, operator .. " " .. date .. " (no cache at " .. cache .. ")")
    end
end

if #failures > 0 then
    print("Could not map:")
    for _, failure in ipairs(failures) do
        print("  " .. failure)
    end
    os.exit(1)
end
