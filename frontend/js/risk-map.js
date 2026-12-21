/* Shared live risk helpers for the Risk Map page and dashboard mini map. */
window.DGRiskMap = (function () {
    'use strict';

    var COLORS = {
        low: '#72B995',
        moderate: '#E9BD69',
        high: '#E69A70',
        extreme: '#D98282'
    };

    /* Same boundaries as the backend flood/earthquake risk_level fields. */
    function colorFor(score) {
        if (score < 0.25) return COLORS.low;
        if (score < 0.5) return COLORS.moderate;
        if (score < 0.75) return COLORS.high;
        return COLORS.extreme;
    }

    function levelFor(score) {
        if (score < 0.25) return 'low';
        if (score < 0.5) return 'moderate';
        if (score < 0.75) return 'high';
        return 'extreme';
    }

    var SEVERITY = { low: 0, moderate: 1, high: 2, extreme: 3 };

    function worseLevel(first, second) {
        var left = first && SEVERITY[first] !== undefined ? first : null;
        var right = second && SEVERITY[second] !== undefined ? second : null;
        if (left === null) return right;
        if (right === null) return left;
        return SEVERITY[left] >= SEVERITY[right] ? left : right;
    }

    function colorForLevel(level) {
        return COLORS[level] || '#8A97A8';
    }

    function fetchJson(url) {
        return fetch(url, { headers: { Accept: 'application/json' }, cache: 'no-store' }).then(function (response) {
            if (!response.ok) throw new Error(url + ' -> ' + response.status);
            return response.json();
        });
    }

    function pool(items, worker, concurrency) {
        var index = 0;
        var active = 0;
        var finished = 0;
        return new Promise(function (resolve) {
            function pump() {
                if (finished >= items.length) {
                    resolve();
                    return;
                }
                while (active < concurrency && index < items.length) {
                    (function (item) {
                        active += 1;
                        Promise.resolve()
                            .then(function () { return worker(item); })
                            .catch(function () { return null; })
                            .then(function () {
                                active -= 1;
                                finished += 1;
                                pump();
                            });
                    })(items[index]);
                    index += 1;
                }
            }
            if (!items.length) {
                resolve();
                return;
            }
            pump();
        });
    }

    function loadProjectCities() {
        return fetchJson('/api/flood-lstm/cities').then(function (data) {
            return (data.cities || []).filter(function (city) {
                return typeof city.latitude === 'number' && typeof city.longitude === 'number';
            }).map(function (city) {
                return {
                    name: city.city,
                    lat: city.latitude,
                    lng: city.longitude,
                    floodAvailable: city.history_available !== false
                };
            });
        });
    }

    /* Fetch live flood risk (OpenWeather inputs only) and live earthquake risk
       for each city, calling onUpdate(city, result, doneCount, totalCount) as
       results arrive. */
    function loadLiveRisk(cities, options) {
        options = options || {};
        var limit = options.limit || cities.length;
        var selected = cities.slice(0, limit);
        var concurrency = options.concurrency || 4;
        var onUpdate = options.onUpdate || function () {};
        var results = {};

        return pool(selected, function (city) {
            var result = { flood: null, quake: null, floodLevel: null, quakeLevel: null };
            var floodStep = city.floodAvailable === false
                ? Promise.resolve()
                : fetchJson('/api/flood-lstm/predict-by-city?live=true&city=' + encodeURIComponent(city.name))
                    .then(function (data) {
                        if (data && data.success && data.prediction) {
                            result.flood = Number(data.prediction.flood_probability);
                            result.floodLevel = data.prediction.risk_level || null;
                            if (data.live_weather && data.live_weather.available) {
                                result.liveRain = data.live_weather.rainfall_mm;
                                result.forecastRain = data.live_weather.forecast_24h_mm;
                                result.liveTemp = data.live_weather.temperature_c;
                                if (data.observation) {
                                    result.liveRiver = data.observation.river_level_m;
                                }
                            }
                        }
                    })
                    .catch(function () { return null; });
            return floodStep
                .then(function () {
                    return fetchJson('/api/earthquake/risk-by-city?city=' + encodeURIComponent(city.name) + '&live=true')
                        .then(function (data) {
                            if (data && data.success && data.prediction) {
                                result.quake = Number(data.prediction.damage_probability);
                                result.quakeLevel = data.prediction.risk_level || null;
                            }
                        })
                        .catch(function () { return null; });
                })
                .then(function () {
                    results[city.name] = result;
                    onUpdate(city, result, Object.keys(results).length, selected.length);
                });
        }, concurrency).then(function () {
            return results;
        });
    }

    return {
        colors: COLORS,
        colorFor: colorFor,
        colorForLevel: colorForLevel,
        levelFor: levelFor,
        worseLevel: worseLevel,
        fetchJson: fetchJson,
        loadProjectCities: loadProjectCities,
        loadLiveRisk: loadLiveRisk
    };
})();
