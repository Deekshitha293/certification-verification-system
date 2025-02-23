from flask import Flask, request, render_template

app = Flask(__name__)

# Function to simulate certificate loading and verification
def load_certificate(file):
    content = file.read().decode('utf-8')
    if content.startswith("-----BEGIN CERTIFICATE-----"):
        return "Verification successful!"
    else:
        return "Invalid PEM file format."

@app.route('/', methods=['GET'])
def index():
    return render_template('index.html', result=None)

@app.route('/verify', methods=['POST'])
def verify():
    if 'certificate' not in request.files:
        return render_template('index.html', result="No file part")
    
    file = request.files['certificate']
    
    if file.filename == '':
        return render_template('index.html', result="No selected file")
    
    if file:
        result = load_certificate(file)
        return render_template('index.html', result=result)

if __name__ == '__main__':
    app.run(debug=True)
