# Third-party software and data

Leaflet 1.9.4: https://github.com/Leaflet/Leaflet
Copyright (c) 2010-2023, Vladimir Agafonkin
Copyright (c) 2010-2011, CloudMade

The bundled Leaflet library uses the following BSD 2-Clause license:

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
POSSIBILITY OF SUCH DAMAGE.

Weather data attribution: NOAA/NWS Aviation Weather Center; native KMPX Level II radar via NSF Unidata public S3 feeds; map boundaries via Iowa Environmental Mesonet. Transparent county and state boundary tiles:
https://mesonet.agron.iastate.edu/ogc/

Radar road lines: U.S. Census Bureau TIGERweb transportation layers.
https://tigerweb.geo.census.gov/tigerwebmain/TIGERweb_apps.html

Air Quality: U.S. EPA AirNow and Minnesota Pollution Control Agency.
https://files.airnowtech.org/airnow/today/reportingarea.dat
https://files.airnowtech.org/airnow/today/cityzipcodes.csv

Solar elevation: NOAA Global Monitoring Laboratory solar position calculations.
https://gml.noaa.gov/grad/solcalc/calcdetails.html


Forecast data: National Weather Service MapClick point forecast JSON/text feed.
https://forecast.weather.gov/MapClick.php?lat=44.9244&lon=-93.414&FcstType=json

Satellite imagery: NOAA GOES-East products and local sector processing/maps by
College of DuPage NEXLAB. Original images, annotations and source credits retained.
https://weather.cod.edu/satrad/

Regional cloud observations: NOAA/NWS Aviation Weather Center complete METAR cache and historical METAR API.
Cloud bases are feet above ground level; original coverage codes are retained.
https://aviationweather.gov/data/api/
https://aviationweather.gov/help/data/

Native radar decoder: MetPy 1.7.1 (NSF Unidata), BSD 3-Clause.
https://github.com/Unidata/MetPy
https://registry.opendata.aws/noaa-nexrad/

National Blend of Models (NBM) CONUS core grids from NOAA via the AWS Open Data Registry
https://registry.opendata.aws/noaa-nbm/
Weather Lab generates local summaries from the model data. Grid extraction uses ECMWF ecCodes and pyproj.
