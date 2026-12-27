-- Firstly, we need to parse the command line arguments
local context = "" -- Type of context (--operators, --dates, --out, --adbas)
local operators = {} -- List of operators to process
local dates = {}     -- List of dates to process
local outdir = "."   -- Default output directory
local script_dir = arg[0]:match("^(.*[/\\])") or "./" -- Folder this script is in
local default_adbas_location = script_dir .. "../main.py"
local adbas_location = default_adbas_location -- Default location of the adbas script

for _, v in ipairs(arg) do
    -- Check if the argument is a context flag
    if v == "--operators" then
        context = "operators"
    elseif v == "--dates" then
        context = "dates"
    elseif v == "--out" then
        context = "out"
    elseif v == "--adbas" then
        context = "adbas"
    elseif v == "--help" or v == "-h" then
        print(
        "Usage: lua manyadbas.lua [--operators op1 op2 ...] [--dates date1 date2 ...] [--out output_directory] [--adbas path_to_adbas_script]")
        os.exit(0)
    else -- Else if it is not a context flag, it must be a value for the current context
        if context == "operators" then
            table.insert(operators, v)
        elseif context == "dates" then
            table.insert(dates, v)
        elseif context == "out" then
            if outdir == "." then
                outdir = v
            else
                print("Warning: Multiple output directories specified. Using the first one: " .. outdir)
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
if context == "" then
    print("Error: No arguments provided. Please use --help for help on how to use this script.")
	os.exit(1)
elseif #operators == 0 then
    print("Error: No operators specified. Use --operators followed by operator names.")
    os.exit(1)
elseif #dates == 0 then
    print("Error: No dates specified. Use --dates followed by date strings.")
    os.exit(1)
end

-- Create the output directory if it does not exist yet
outdir = outdir:gsub("([^:/\\])[/\\]+$", "%1") -- A trailing backslash would escape the closing quote
if package.config:sub(1, 1) == "\\" then       -- Windows
    local windows_outdir = outdir:gsub("/", "\\")
    os.execute(string.format('if not exist "%s\\" mkdir "%s"', windows_outdir, windows_outdir))
else
    os.execute(string.format('mkdir -p "%s"', outdir))
end

-- Next, we can process the operators and dates into adbas, one by one.
for _, operator in ipairs(operators) do
    for _, date in ipairs(dates) do
        local command = string.format('python "%s" cache --operator "%s" --date "%s" --save-cache "%s"', adbas_location, operator, date, outdir)
        print("Executing command: " .. command)
        os.execute(command)
    end
end
