from flask import Flask, request, jsonify
from OMPython import ModelicaSystem
from flask_sqlalchemy import SQLAlchemy
import uuid
import os
import json
from datetime import datetime
import threading


# set openmodelica path
hps_s = ModelicaSystem(r"/home/omuser/.openmodelica/libraries/OpenHPL 3.0.1/package.mo", "OpenHPL.Examples.SimpleGen")

app = Flask(__name__)

# init database
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///sim_jobs.db'
db = SQLAlchemy(app)

# init result dir
RESULT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "sim_results"))
os.makedirs(RESULT_DIR, exist_ok=True)

# create sim_jobs
class SimJob(db.Model):
    """sim job model"""

    STATUS_PENDING = 'pending'
    STATUS_RUNNING = 'running'
    STATUS_SUCCEEDED = 'succeeded'
    STATUS_FAILED = 'failed'

    __tablename__ = 'sim_jobs'

    job_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    status = db.Column(db.String(20), nullable=False)
    params = db.Column(db.String(500), nullable=False)
    result_file = db.Column(db.String(200))
    error_message = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, default=datetime.now())
    def get_params_dict(self):
        return json.loads(self.params)

# create database tables
with app.app_context():
    db.create_all()


def run_sim_thread(job_id):
    """
    run sim job in background, update job status when done
    """
    hps_s.simulate(resultfile=RESULT_DIR + "/" + str(job_id) + ".mat")

    # update job status
    with app.app_context():
        job = SimJob.query.filter_by(job_id=job_id).first()
        job.status = SimJob.STATUS_SUCCEEDED
        job.result_file = RESULT_DIR + "/" + str(job_id) + ".mat"
        db.session.commit()

@app.route('/api/ready', methods=['GET'])
def ready():
    """report backend readiness after OpenHPL model initialization"""
    return jsonify({
        'ready': True,
        'model': 'OpenHPL.Examples.SimpleGen'
    })

@app.route('/api/simulate', methods=['POST'])
def start_simulation():
    """start sim job, return job_id"""
    data = request.get_json() or {}
    flow_rate = data.get('flow_rate', 50)
    gate_opening = data.get('gate_opening', 70)
    head = data.get('head', 120)
    sim_time = data.get('simulation_time', 30)
    simulation_step_size = data.get('simulation_step_size', 1.00)

    # create sim job in database
    job = SimJob(status=SimJob.STATUS_PENDING, params=json.dumps({'flow_rate': flow_rate, 'gate_opening': gate_opening, 'head': head, 'simulation_step_size': simulation_step_size, 'simulation_time': sim_time}), created_at=datetime.now())
    db.session.add(job)
    db.session.commit()
    job_id = job.job_id

    # start sim job in background, save 
    hps_s.setParameters(pvals={"turbine.H_n": head, "turbine.Vdot_n": flow_rate, "turbine.u_n": gate_opening})
    hps_s.setSimulationOptions(simOptions={"stepSize":simulation_step_size, "stopTime":sim_time})
    # hps_s.simulate(resultfile=RESULT_DIR + "/" + job_id + ".mat")
    thread = threading.Thread(target=run_sim_thread, args=(job_id,))
    thread.start()

    job.status = SimJob.STATUS_RUNNING
    job.created_at = datetime.now()
    db.session.commit()

    return jsonify({
        'status': 'accepted',
        'job_id': job_id,
        'message': 'Sim started !'
    })

@app.route('/api/results', methods=['GET'])
def get_all_results():
    """get all sim results"""
    jobs = SimJob.query.order_by(SimJob.created_at.desc()).all()
    results = []
    for job in jobs:
        results.append({
            'job_id': job.job_id,
            'status': job.status,
            'params': job.get_params_dict(),
            'created_at': job.created_at
        })
    return jsonify({
        'results': results
    })


@app.route('/api/results/<job_id>', methods=['GET'])
def get_results(job_id):
    """get sim results"""
    # find job in database
    job = SimJob.query.filter_by(job_id=job_id).first()
    if not job:
        return jsonify({'error': 'Job not found'}), 404

    if job.status != SimJob.STATUS_SUCCEEDED:
        return jsonify({'error': 'Job not completed'}), 400

    # read sim results from file
    time, power = hps_s.getSolutions(varList=["time", "simpleGen.power.y"], resultfile=job.result_file)
    print(time, power)

    return jsonify({
        'job_id': job_id,
        'status': 'completed',
        'time': time.tolist(),
        'power': power.tolist()
    })

if __name__ == '__main__':
    app.run(debug=True, port=5000)
