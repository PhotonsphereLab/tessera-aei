# TESSERA-AEI driver for CASSIA (called by adapters/cassia.py through Rscript).
#
#   Rscript cassia_driver.R <request folder>
#
# The request folder holds: request.csv (name,value: library, commit, weather, out), settings.csv
# (name,value: every CASSIA_cpp argument set by the framework, as text, plus parameter_tables) and
# parameters_in.csv (name,value: site values of the parameterisation, set in column `site` of the
# parameters table). The driver
#   1. loads CASSIA from the given library and checks that it was installed from the requested
#      commit (RemoteSha in its DESCRIPTION, written when CASSIA is installed from the pinned commit);
#   2. reads the weather CSV (data.table::fread, exact round trip of the exported doubles);
#   3. builds the parameter tables (parameter_tables = "initialize_parameters": pPREL with N_parameters,
#      parameters, sperling and Throughfall from CASSIA::initialize_parameters(calibration = FALSE), as
#      in the author's notebooks; "package": CASSIA_cpp's own defaults), sets the parameterisation's
#      site values, and calls CASSIA_cpp() with every setting explicit;
#   4. writes, to the request folder: outputs.csv (daily; date and the transfer outputs), budget.csv
#      (daily carbon pools and fluxes per tree, for the donor budget), parameters.csv
#      (CASSIA's parameter tables actually used, long format) and info.csv (R and CASSIA identity).
# Numbers are written with 17 significant digits so they read back exactly.

args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 1) stop("usage: Rscript cassia_driver.R <request folder>")
folder <- args[1]
kv <- function(file) {
  t <- utils::read.csv(file.path(folder, file), colClasses = "character", na.strings = character(0))
  stats::setNames(t$value, t$name)
}
request <- kv("request.csv")
settings <- kv("settings.csv")

.libPaths(c(request[["library"]], .libPaths()))
suppressPackageStartupMessages(library(CASSIA, lib.loc = request[["library"]]))
installed <- utils::packageDescription("CASSIA", lib.loc = request[["library"]])
if (is.null(installed$RemoteSha) || installed$RemoteSha != request[["commit"]]) {
  stop(sprintf("installed CASSIA is from commit %s, the experiment pins %s (reinstall with install_cassia.sh)",
               if (is.null(installed$RemoteSha)) "unknown" else installed$RemoteSha, request[["commit"]]))
}

weather <- as.data.frame(data.table::fread(request[["weather"]], na.strings = "NA"))
names(weather)[names(weather) == "Date"] <- "dates"
weather$dates <- as.Date(weather$dates)

as_value <- function(x) {
  if (x %in% c("true", "false")) return(x == "true")
  number <- suppressWarnings(as.numeric(x))
  if (!is.na(number)) return(number)
  x
}
not_arguments <- c("parameter_tables")   # recorded by the framework, not a CASSIA_cpp argument
call_args <- lapply(settings[!names(settings) %in% not_arguments], as_value)

site <- settings[["site"]]
tables <- list(pPREL = formals(CASSIA::CASSIA_cpp)$pPREL, parameters = CASSIA::parameters_p,
               sperling = CASSIA::sperling_p, common = CASSIA::common_p, ratios = CASSIA::ratios_p)
tables$pPREL <- eval(tables$pPREL)
mode <- if ("parameter_tables" %in% names(settings)) settings[["parameter_tables"]] else "package"
if (mode == "initialize_parameters") {
  p <- CASSIA::initialize_parameters(calibration = FALSE)
  tables$pPREL <- c(p$pPREL, p$N_parameters)
  tables$parameters <- p$parameters_test
  tables$sperling <- p$sperling_test
  call_args$Throughfall <- p$Throughfall
} else if (mode != "package") {
  stop("unknown parameter_tables: ", mode)
}
site_values <- if (file.exists(file.path(folder, "parameters_in.csv"))) kv("parameters_in.csv") else character(0)
for (name in names(site_values)) {
  if (!name %in% rownames(tables$parameters)) stop("not a CASSIA parameter: ", name)
  tables$parameters[name, site] <- as.numeric(site_values[[name]])
}
# Stand density: since 169b1bd no_trees is also a parameter-table row, which the no_trees argument overrides
# inside CASSIA_cpp(); set it here too so the recorded tables show the density actually used.
if ("no_trees" %in% names(call_args) && "no_trees" %in% rownames(tables$parameters)) {
  tables$parameters["no_trees", ] <- call_args$no_trees
}
if (mode != "package" || length(site_values)) call_args[names(tables)] <- tables
# GPP reference: CASSIA_cpp's own default, evaluated here with the same arguments and passed explicitly,
# so the record holds the table actually used (the built-in GPP_ref up to ec9da51; since 90224f2
# build_gpp_ref(weather, pPREL, preles), a climatology of the run's own PRELES GPP). Same result as the default.
if (!"GPP_ref_in" %in% names(call_args)) {
  env <- list2env(c(list(weather = weather), call_args), parent = asNamespace("CASSIA"))
  if (is.null(env$pPREL)) env$pPREL <- tables$pPREL
  call_args$GPP_ref_in <- eval(formals(CASSIA::CASSIA_cpp)$GPP_ref_in, env)
}
formal <- names(formals(CASSIA::CASSIA_cpp))
unknown <- setdiff(names(call_args), formal)
if (length(unknown)) stop("not CASSIA_cpp arguments: ", paste(unknown, collapse = ", "))

out <- do.call(CASSIA::CASSIA_cpp, c(list(weather = weather), call_args))

fmt <- function(x) ifelse(is.na(x), "NA", sprintf("%.17g", x))
turnover <- out$Turnover
growth <- out$Growth
table <- data.frame(
  date = format(weather$dates, "%Y-%m-%d"),
  needle_litter_carbon_per_tree = fmt(turnover$needle_litter),
  needle_litter_nitrogen_per_tree = fmt(turnover$needle_litter_N),
  cone_litter_carbon_per_tree = fmt(turnover$cone_litter),
  root_litter_carbon_per_tree = fmt(turnover$root_litter),
  mycorrhiza_litter_carbon_per_tree = fmt(turnover$mycorrhiza_litter),
  symbiont_carbon_per_tree = fmt(out$Sugar$sugar_to_mycorrhiza),
  leaf_mass = fmt(growth$leaf_mass),
  needle_growth = fmt(growth$needle_growth),
  needle_carbon_per_tree = fmt(growth$leaf_mass),
  stem_diameter = fmt(out$Culm_Growth$culm_growth_diameter),
  tree_height = fmt(out$Culm_Growth$culm_growth_height),
  gross_primary_production = fmt(out$Preles$GPP),
  root_litter_nitrogen_per_tree = fmt(turnover$root_litter_N),
  mycorrhiza_litter_nitrogen_per_tree = fmt(turnover$mycorrhiza_litter_N),
  fine_root_carbon_per_tree = fmt(out$Culm_Growth$culm_growth_roots),
  mycorrhiza_carbon_per_tree = fmt(out$Culm_Growth$culm_growth_mycorrhiza))
data.table::fwrite(table, file.path(folder, "outputs.csv"), quote = FALSE)

# Carbon pools and fluxes for the donor budget (adapters/cassia_budget.py), kg C tree-1 (d-1).
# GPP per tree as inside CASSIA: g C m-2 / no_trees * 10000 / 1000.
no_trees <- if ("no_trees" %in% names(call_args)) call_args$no_trees else tables$parameters["no_trees", site]
budget <- data.frame(
  date = format(weather$dates, "%Y-%m-%d"),
  gpp = fmt(out$Preles$GPP / no_trees * 10000 / 1000),
  needle_pool = fmt(growth$leaf_mass), needle_growth = fmt(growth$needle_growth),
  needle_litter = fmt(turnover$needle_litter),
  root_pool = fmt(out$Culm_Growth$culm_growth_roots), root_growth = fmt(turnover$root_growth),
  root_litter = fmt(turnover$root_litter),
  mycorrhiza_pool = fmt(out$Culm_Growth$culm_growth_mycorrhiza),
  mycorrhiza_growth = fmt(turnover$mycorrhiza_growth), mycorrhiza_litter = fmt(turnover$mycorrhiza_litter),
  mycorrhiza_reserve = fmt(out$Sugar$mycorrhiza_carbon_balance),
  symbiont_carbon = fmt(out$Sugar$sugar_to_mycorrhiza), exuded_carbon = fmt(out$Sugar$sugar_to_soil),
  bud_growth = fmt(growth$bud_growth), cone_litter = fmt(turnover$cone_litter),
  height_growth = fmt(growth$height_growth), stem_growth = fmt(growth$diameter_growth),
  respiration_growth = fmt(growth$respiration_growth),
  respiration_maintenance = fmt(growth$respiration_maintenance),
  sugar_and_starch = fmt(out$Sugar$sugar + out$Sugar$starch))
data.table::fwrite(budget, file.path(folder, "budget.csv"), quote = FALSE)

# Parameter tables CASSIA used (the ones passed above; the others are the package's own).
tables <- list(parameters_p = tables$parameters, sperling_p = tables$sperling, pPREL = tables$pPREL,
               ratios_p = tables$ratios, common_p = tables$common, repo_p = CASSIA::repo_p,
               parameters_R = CASSIA::parameters_R, GPP_ref_in = call_args$GPP_ref_in,
               Throughfall = if (is.null(call_args$Throughfall)) NA else call_args$Throughfall)
long <- list()
for (name in names(tables)) {
  x <- tables[[name]]
  if (is.null(dim(x))) x <- matrix(unlist(x), ncol = 1, dimnames = list(names(unlist(x)), "value"))
  x <- as.matrix(x)
  rn <- if (is.null(rownames(x))) as.character(seq_len(nrow(x))) else rownames(x)
  cn <- if (is.null(colnames(x))) as.character(seq_len(ncol(x))) else colnames(x)
  long[[name]] <- data.frame(table = name, row = rep(rn, times = ncol(x)), column = rep(cn, each = nrow(x)),
                             value = fmt(suppressWarnings(as.numeric(x))))
}
data.table::fwrite(do.call(rbind, long), file.path(folder, "parameters.csv"), quote = TRUE)

info <- data.frame(name = c("r_version", "cassia_version", "cassia_commit", "cassia_library"),
                   value = c(R.version.string, as.character(installed$Version), installed$RemoteSha,
                             normalizePath(request[["library"]], winslash = "/")))
utils::write.csv(info, file.path(folder, "info.csv"), row.names = FALSE)
