# Water System Project

## TODO
- At present, we are merely implementing all the ideas as quickly as possible.
- Only the panel for the hydroelectric simulation has been created. 
- All the contents in this directory will be moved to another directory.

## Project Background
- Load the SimpleGen model using the OpenHPL open-source tool for hydroelectric station simulation.
- Need to encapsulate the existing Python execution code into a web application to achieve front-end parameter configuration, start the simulation, back-end (Flask) invocation of OpenHPL to run the simulation, and finally return the data and visualize the results on the front-end. 
- The front-end is implemented using Vue3 + TailwindCSS for interface layout and interaction.

## OpenModelica Python Interface (OMPython, use to run the simulation)
https://openmodelica.org/doc/OpenModelicaUsersGuide/latest/ompython.html

## Tech List
- Backend: Flask
  - Simulation: OMPython
  - Database: SQLite
- Frontend: Vue3 + tailwind + vite

## Important Environment
- OpenModelica install
- Use OpenModelica install OpenHPL


## Start Project

```
cd backend
pip install -r requirements.txt
flask --app main.py run
```
```
cd frontend
pnpm install
pnpm run dev
```