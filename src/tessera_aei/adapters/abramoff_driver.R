# Runs Century or Millennial v2 with the authors' own functions (repository rabramoff/Millennial, branch v2),
# sourced unedited from the pinned copy. Called by adapters/abramoff.py:
#   Rscript --vanilla abramoff_driver.R WORK_FOLDER
#
# Integration as the authors' Run_Model: deSolve::ode, method rk4, one step per day. Run_Model only repeats whole
# 365-day years, so ode is called here. Two treatments of the daily inputs (config 'inputs'):
#   daily   each day is integrated with its own values, so the litter of a day is exactly what enters that day
#   linear  interpolated between days, as in Run_Model (used to check this driver against Run_Model)
#
# In the work folder: config.csv and parameters.csv (name, value), forcing.csv (soil_temperature [degC],
# soil_water [m3 m-3], litter [g C m-2 d-1]), and for a run state.csv (name, value).

work <- commandArgs(trailingOnly = TRUE)[1]
path <- function(name) file.path(work, name)
pairs <- function(name) {
  d <- read.csv(path(name), colClasses = "character")
  setNames(as.list(d$value), d$name)
}
config <- pairs("config.csv")
suppressPackageStartupMessages({ library(deSolve); library(rootSolve) })
source(file.path(config$model_dir, "R/simulation/run_functions.R"))
source(file.path(config$model_dir, config$derivs_file))
derivs <- get(config$derivs)
pools <- strsplit(config$pools, " ")[[1]]
co2 <- config$co2_state == "yes"                 # the model returns its CO2 as a sixth state
parameters <- lapply(pairs("parameters.csv"), as.numeric)
forcing <- read.csv(path("forcing.csv"))
steps <- as.integer(config$steps_per_day)

full <- function(state) if (co2) c(state[pools], CO2 = 0) else state[pools]

# states at the end of every day, one row per day
integrate <- function(state, f) {
  n <- nrow(f)
  if (config$inputs == "linear") {
    at <- function(v) approxfun(1:(n + 1), c(v, v[n]))
    out <- ode(y = state, times = 1:(n + 1), func = derivs, parms = parameters, forc_st = at(f$soil_temperature),
               forc_sw = at(f$soil_water), forc_npp = at(f$litter), method = "rk4")
    return(out[-1, -1, drop = FALSE])
  }
  out <- matrix(NA_real_, n, length(state), dimnames = list(NULL, names(state)))
  times <- seq(0, 1, length.out = steps + 1)
  for (i in 1:n) {
    st <- f$soil_temperature[i]; sw <- f$soil_water[i]; npp <- f$litter[i]
    day <- ode(y = state, times = times, func = derivs, parms = parameters, forc_st = function(t) st,
               forc_sw = function(t) sw, forc_npp = function(t) npp, method = "rk4")
    state[] <- day[steps + 1, -1]
    out[i, ] <- state
  }
  out
}

save_pairs <- function(name, values)
  write.csv(data.frame(name = names(values), value = vapply(values, function(v)
    if (is.numeric(v)) sprintf("%.17g", v) else as.character(v), "")), path(name), row.names = FALSE)

if (config$mode == "spinup") {
  # 1. the authors' steady state for the mean of the inputs; 2. the mean year, repeated until it no longer drifts
  d <- data.frame(forc_st = forcing$soil_temperature, forc_sw = forcing$soil_water, forc_npp = forcing$litter)
  first <- Solve_Model(d, derivs, parameters, state = setNames(rep(1, length(pools)), pools))
  if (!isTRUE(attr(first, "steady")) || any(!is.finite(first$y)) || any(first$y < 0))
    stop("the authors' solver found no steady state")
  state <- first$y[pools]
  steady <- sum(state)
  previous <- steady; years <- 0; change <- NA; stopped <- FALSE
  repeat {
    end <- integrate(full(state), forcing)[nrow(forcing), ]
    state <- end[pools]
    now <- sum(state)
    change <- abs(now - previous) / max(now, 1e-9)
    years <- years + 1
    flux <- if (co2) end[["CO2"]] / nrow(forcing) else mean(forcing$litter) - (now - previous) / nrow(forcing)
    previous <- now
    if (config$method == "convergence" && change < as.numeric(config$tolerance) && years > as.numeric(config$min_years)) {
      stopped <- TRUE; break
    }
    if (years >= as.numeric(config$max_years)) break
  }
  save_pairs("state_out.csv", as.list(state))
  save_pairs("summary.csv", list(years = years, stopped_early = stopped, final_relative_change = change,
                                 last_year_mean_flux = flux, steady_state_carbon = steady))
} else {
  state <- unlist(lapply(pairs("state.csv"), as.numeric))
  out <- integrate(full(state), forcing)
  if (any(!is.finite(out))) stop("the model returned values that are not finite")
  write.csv(as.data.frame(apply(out, 2, function(v) sprintf("%.17g", v))), path("states.csv"), row.names = FALSE, quote = FALSE)
}
save_pairs("environment.csv", list(R = as.character(getRversion()), deSolve = as.character(packageVersion("deSolve")),
                                   rootSolve = as.character(packageVersion("rootSolve"))))
