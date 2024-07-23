document.getElementById('search-form').addEventListener('submit', function (event) {
    event.preventDefault();

    const companyName = document.getElementById('company-name').value;

    fetch('/search', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded'
        },
        body: `company_name=${encodeURIComponent(company_name)}`
    })
    .then(response => {
        if (response.ok) {
            return response.blob();
        } else {
            throw new Error('Failed to generate PDF');
        }
    })
    .then(blob => {
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${companyName}_summary.pdf`;
        a.click();
    })
    .catch(error => console.error('Error:', error));
});
